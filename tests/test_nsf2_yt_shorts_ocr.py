"""Fail-closed YouTube Shorts blank-Litho OCR resolution tests."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from robotapp.ui import Element
from robotapp.warmup import nichebench as bench
from robotapp.warmup import seed_steer
from robotapp.warmup.playback_proof import PlaybackProofVerdict
from robotapp.warmup.replay_screen import SimClock
from robotapp.warmup.seed_steer import Nsf2VerifiedLoopState
from robotapp.warmup.youtube import YouTubeWarmup

from test_nsf2_youtube import _YouTubeLongSessionScreen, _make_driver as _make_yt_driver


YT = "com.google.android.youtube:id/"


def _blank_litho_shorts() -> list[Element]:
    """Model of nsf2_yt_pre5 screen-0022: real Shorts controls with all accessibility labels blank."""
    return [
        Element(resource_id=f"{YT}reel_watch_fragment_root", bounds=(0, 108, 1080, 2196)),
        Element(resource_id=f"{YT}reel_player_overlay_root", bounds=(0, 108, 1080, 2196)),
        Element(resource_id=f"{YT}reel_watch_player", bounds=(0, 108, 1080, 2196)),
        Element(resource_id=f"{YT}reel_time_bar", bounds=(0, 0, 1080, 2460)),
        Element(desc="Search", bounds=(804, 120, 924, 240), clickable=True),
        Element(desc="More actions", bounds=(948, 120, 1068, 240), clickable=True),
        Element(bounds=(888, 1104, 1080, 2196), clickable=True),
        Element(bounds=(0, 1974, 1080, 2160), clickable=True),
        Element(desc="Home", bounds=(0, 2196, 270, 2340), clickable=True),
        Element(desc="Shorts", bounds=(270, 2196, 540, 2340), clickable=True),
        Element(desc="Create", bounds=(540, 2196, 810, 2340), clickable=True),
        Element(desc="You", bounds=(810, 2196, 1080, 2340), clickable=True),
        Element(desc="0 minutes 0 seconds of 0 minutes 8 seconds", bounds=(0, 2123, 1080, 2267), clickable=True),
    ]


def _valid_ocr(caption: str = "Hololive clip 1", handle: str = "@hololive") -> list[Element]:
    return [
        Element(text=handle, desc=handle, resource_id="vision:ocr",
                bounds=(48, 1780, 640, 1840), clickable=True),
        Element(text="Subscribe", desc="Subscribe", resource_id="vision:ocr",
                bounds=(80, 1900, 360, 1970), clickable=True),
        Element(text="Like", desc="Like", resource_id="vision:ocr",
                bounds=(930, 1450, 1040, 1540), clickable=True),
        Element(text="Share", desc="Share", resource_id="vision:ocr",
                bounds=(930, 1550, 1040, 1640), clickable=True),
        Element(text="Remix", desc="Remix", resource_id="vision:ocr",
                bounds=(930, 1700, 1040, 1790), clickable=True),
        Element(text=caption, desc=caption, resource_id="vision:ocr", bounds=(48, 1850, 820, 1925)),
    ]


def _meta_worker() -> SimpleNamespace:
    worker = SimpleNamespace(
        spec=SimpleNamespace(platform="youtube"),
        screen=SimpleNamespace(size=lambda: (1080, 2460)),
    )
    worker._SHORTS_META_IGNORE = YouTubeWarmup._SHORTS_META_IGNORE
    worker._extract_shorts_meta = YouTubeWarmup._extract_shorts_meta.__get__(worker)
    return worker


def _ocr_label(text: str) -> Element:
    return Element(text=text, desc=text, resource_id="vision:ocr", bounds=(48, 1200, 460, 1260))


def test_blank_litho_shorts_without_ocr_stays_fail_closed():
    els = _blank_litho_shorts()
    assert seed_steer.is_youtube_blank_litho_shorts_container(els) is True
    assert seed_steer.is_real_video_player("youtube", els, long_form=False) is False
    assert bench.playback_identity(_meta_worker(), els, long_form=False) is None


def test_blank_litho_shorts_with_valid_ocr_is_real_player_and_identity():
    els = _blank_litho_shorts() + _valid_ocr()
    assert seed_steer.is_real_video_player("youtube", els, long_form=False) is True
    assert bench.playback_identity(_meta_worker(), els, long_form=False) == ("hololive", "Hololive clip 1")


@pytest.mark.parametrize("label", ["Sponsored", "Skip ad", "Install", "Paused"])
def test_ocr_negative_labels_reject_blank_litho_shorts(label):
    els = _blank_litho_shorts() + _valid_ocr() + [_ocr_label(label)]
    assert seed_steer.is_real_video_player("youtube", els, long_form=False) is False
    assert bench.playback_identity(_meta_worker(), els, long_form=False) is None


def test_ocr_missing_handle_and_subscribe_rejects_blank_litho_shorts():
    ocr = [
        Element(text="Like", desc="Like", resource_id="vision:ocr", bounds=(930, 1450, 1040, 1540)),
        Element(text="Share", desc="Share", resource_id="vision:ocr", bounds=(930, 1550, 1040, 1640)),
        Element(text="Hololive clip 1", desc="Hololive clip 1", resource_id="vision:ocr", bounds=(48, 1850, 820, 1925)),
    ]
    els = _blank_litho_shorts() + ocr
    assert seed_steer.is_real_video_player("youtube", els, long_form=False) is False
    assert bench.playback_identity(_meta_worker(), els, long_form=False) is None


def test_ocr_search_query_present_rejects_blank_litho_shorts():
    els = _blank_litho_shorts() + _valid_ocr() + [
        Element(text="hololive", resource_id=f"{YT}search_query", bounds=(168, 132, 672, 228), clickable=True),
    ]
    assert seed_steer.is_real_video_player("youtube", els, long_form=False) is False
    assert bench.playback_identity(_meta_worker(), els, long_form=False) is None


class _BlankOcrScreen:
    def __init__(self, a11y_frames: list[list[Element]], ocr_frames: list[list[Element]]):
        self.a11y_frames = a11y_frames
        self.ocr_frames = ocr_frames
        self.idx = 0

    def size(self) -> tuple[int, int]:
        return (1080, 2460)

    def elements(self, *, force_ocr: bool = False) -> list[Element]:
        idx = min(self.idx, len(self.a11y_frames) - 1)
        base = list(self.a11y_frames[idx])
        if force_ocr:
            return base + list(self.ocr_frames[min(self.idx, len(self.ocr_frames) - 1)])
        return base


def test_sample_probe_feed_youtube_resolves_blank_a11y_with_ocr_and_skips_ocr_ad(monkeypatch):
    a11y = [_blank_litho_shorts(), _blank_litho_shorts(), _blank_litho_shorts()]
    ocr = [
        _valid_ocr("Hololive clip 1"),
        _valid_ocr("Hololive ad clip") + [_ocr_label("Sponsored")],
        _valid_ocr("Hololive clip 2"),
    ]
    screen = _BlankOcrScreen(a11y, ocr)
    driver = SimpleNamespace(
        check_environment=lambda: None,
        swipe_next_feed_item=lambda: setattr(screen, "idx", screen.idx + 1),
    )
    gate = SimpleNamespace(
        driver=driver,
        platform="youtube",
        screen=screen,
        read=lambda: list(a11y[min(screen.idx, len(a11y) - 1)]),
        tap=lambda *_args, **_kwargs: True,
    )
    worker = _meta_worker()
    worker.poster = SimpleNamespace(_back_to_feed=lambda: None)
    worker._seed_playing = lambda elements, *, shorts: YouTubeWarmup._seed_playing(elements, shorts=shorts)
    monkeypatch.setattr(bench, "PhoneGateReader", lambda _worker: gate)
    result = bench.CaseResult("yt_ocr_feed", "youtube", "feed")
    bench.sample_probe_feed(worker, result, 3, require_organic_surface=True)
    assert result.checkpoints["feed_positions_read"] == 3
    assert result.feed_total == 2
    assert result.checkpoints["organic_feed_confirmed"] is True


class _ReadingObserver:
    def __init__(self):
        self.states: list[dict] = []

    def observe_watch(self, _driver, watch_fn, seconds, *, long_form, start_state, read_end_state):
        self.states.append(start_state)
        spent = watch_fn(seconds)
        self.states.append(read_end_state())
        self.states.append(read_end_state())
        verdict = PlaybackProofVerdict(
            verified=True,
            reason="ok",
            app="youtube",
            long_form=long_form,
            start_identity=start_state["identity"],
            middle_identity=self.states[1]["identity"],
            end_identity=self.states[2]["identity"],
            identity_stable=True,
            frames_captured=3,
        )
        return spent, verdict, self.states[-1]


def test_watch_evidence_read_player_state_resolves_ocr_shorts_identity_stable(tmp_path):
    screen = _BlankOcrScreen([_blank_litho_shorts()], [_valid_ocr()])
    driver = SimpleNamespace(
        screen=screen,
        search_ledger_path=tmp_path / "ledger.json",
        emit=lambda _ev: None,
        watch_slice_loop=lambda seconds: float(seconds),
        clock=lambda: 0.0,
        item=None,
        end_item=lambda: None,
    )
    worker = _meta_worker()
    worker.screen = screen
    worker.driver = driver
    observer = _ReadingObserver()
    watch = bench.WatchEvidence(worker, require_playback_proof=True, proof_observer=observer)
    driver.watch_slice_loop(5.0)
    assert len(observer.states) == 3
    assert all(s["real_player"] is True for s in observer.states)
    assert all(s["ad_detected"] is False for s in observer.states)
    assert all(s["paused_or_loading"] is False for s in observer.states)
    assert [s["identity"] for s in observer.states] == [
        ("hololive", "Hololive clip 1"),
        ("hololive", "Hololive clip 1"),
        ("hololive", "Hololive clip 1"),
    ]
    assert watch.pending is not None
    assert watch.pending["identity"] == ("hololive", "Hololive clip 1")


def test_long_session_skips_non_niche_short_then_watches_next_niche_short(tmp_path):
    chains = {
        "Tile P0-0": [
            {"creator": "@plaincreator", "caption": "Homemade pasta recipe #cooking #food"},
            {"creator": "@hololiveEnglish", "caption": "Hololive clip 1 #hololive"},
        ],
    }
    clock = SimClock(start=0.0)
    screen = _YouTubeLongSessionScreen(chains=chains)
    screen.state = "channel"
    screen.shorts_tab_selected = True
    driver, events = _make_yt_driver(
        screen, clock, tmp_path=tmp_path, watch_time_s=900, nsf2_long_session=True,
    )
    # Make driver.clip_kind treat pasta as niche while brand creators.is_niche rejects it.
    driver.spec.niche_keywords = [*driver.spec.niche_keywords, "pasta"]
    begin_calls: list[list[str]] = []
    original_begin = driver.begin_item

    def record_begin(*args, **kwargs):
        begin_calls.append(list(kwargs.get("texts") or []))
        return original_begin(*args, **kwargs)

    driver.begin_item = record_begin
    worker = YouTubeWarmup(driver)
    verified_state = Nsf2VerifiedLoopState(driver, target=1)
    watched = worker._watch_seed_channel_long_session(
        "hololiveenglish", "hololive English", driver.clock() + 600,
        verified_state=verified_state, seen_clips=set(),
    )
    assert watched == 1
    assert 36.0 * 0.7 - 1.0 <= driver.watch_s <= 36.0 * 1.3 + 1.0
    assert len(begin_calls) == 1
    assert any("Hololive clip 1" in text for text in begin_calls[0])
    assert not any("pasta" in text.casefold() for text in begin_calls[0])
    assert len([ev for ev in events if ev.get("t") == "seed_watch"]) == 1


def test_long_session_non_niche_skip_limit_backs_out_to_channel(tmp_path):
    chains = {
        "Tile P0-0": [
            {"creator": "@randomchef", "caption": f"Homemade pasta recipe {i} #cooking"}
            for i in range(10)
        ],
    }
    clock = SimClock(start=0.0)
    screen = _YouTubeLongSessionScreen(chains=chains)
    screen.state = "channel"
    screen.shorts_tab_selected = True
    driver, events = _make_yt_driver(
        screen, clock, tmp_path=tmp_path, watch_time_s=900, nsf2_long_session=True,
    )
    worker = YouTubeWarmup(driver)
    verified_state = Nsf2VerifiedLoopState(driver, target=10)

    watched = worker._watch_seed_channel_long_session(
        "hololiveenglish", "hololive English", driver.clock() + 600,
        verified_state=verified_state, seen_clips=set(),
    )

    assert watched == 0
    assert screen.state == "channel"
    assert ("back_to_channel", 0) in screen.trace
    assert not any(ev.get("t") == "seed_watch" for ev in events)


# Exact vision:ocr element rows copied from real pre6 blank-Litho YouTube Shorts captures
# (data/nichebench/20261215-164027-009848-youtube-nsf2_yt_pre6). Inline so tests never
# depend on gitignored capture files.
_PRE6_OCR_ROWS: dict[str, list[tuple[str, tuple[int, int, int, int]]]] = {
    "0018": [
        ("4:41AMMA", (60, 39, 296, 73)),
        ("GhastlyYokai", (215, 403, 501, 448)),
        ("$50.00", (576, 401, 731, 447)),
        ("HeyMerryChristmasIna.TomorrowIplan", (79, 501, 944, 549)),
        ("onpopping thebigquestiontomyspecial", (76, 552, 933, 603)),
        ("someone.CanIgetyourblessing?Now", (77, 609, 885, 653)),
        ("whattimeisyournextstreamsoican", (77, 663, 860, 708)),
        ("mentallypreparemyself?", (76, 727, 585, 777)),
        ("HEY MERRY", (233, 889, 812, 996)),
        ("CHRISTMASINA", (160, 1007, 927, 1108)),
        ("someu", (32, 1176, 160, 1221)),
        ("blessing", (32, 1219, 212, 1273)),
        ("52K", (951, 1219, 1021, 1257)),
        ("yournext", (35, 1276, 227, 1316)),
        ("mentally", (33, 1317, 217, 1363)),
        ("218", (951, 1400, 1020, 1439)),
        ("Save", (941, 1577, 1031, 1620)),
        ("Share", (935, 1756, 1037, 1803)),
        ('Search"ina funny moments"', (145, 1775, 605, 1817)),
        ("@SimpostingCh", (167, 1896, 473, 1939)),
        ("Subscribe", (531, 1897, 695, 1932)),
        ("Remix", (932, 1941, 1040, 1979)),
        ("This Superchat Is Slick It Caught Ina Off", (40, 1991, 793, 2040)),
        ("Ina Is Back! And Nerissa And Kiara.", (68, 2091, 712, 2128)),
    ],
    "0021": [
        ("4:42AMMA", (60, 39, 299, 75)),
        ("O  : 器", (721, 28, 924, 83)),
        ("69", (936, 43, 973, 68)),
        ("osJreo", (16, 112, 227, 151)),
        ("kin@", (0, 184, 188, 281)),
        ("52K", (952, 1217, 1017, 1257)),
        ("W", (957, 1320, 992, 1379)),
        ("218", (951, 1397, 1017, 1437)),
        ("Save", (944, 1580, 1029, 1619)),
        ("Share", (933, 1756, 1040, 1800)),
        ('Search "ina funny moments"', (149, 1775, 608, 1816)),
        ("@SimpostingCh", (167, 1893, 473, 1941)),
        ("Subscribe", (529, 1895, 697, 1933)),
        ("Remix", (931, 1940, 1040, 1977)),
        ("This Superchat Is Slick It Caught Ina Off ..", (48, 1993, 819, 2037)),
        ("InaIsBack!AndNerissaAndKiara...", (119, 2091, 729, 2128)),
    ],
    "0024": [
        ("4:42AMMGA", (57, 35, 389, 75)),
        ("You shouldn't go Finland in the winter.", (3, 473, 1043, 535)),
        ("It's just dark", (355, 553, 689, 615)),
        ("Ranua, Finland", (336, 707, 761, 764)),
        ("437K", (947, 1221, 1013, 1253)),
        ("3,066", (933, 1392, 1032, 1443)),
        ("Save", (945, 1585, 1028, 1617)),
        ("Share", (932, 1756, 1039, 1800)),
        ("@jarcce", (167, 1895, 329, 1944)),
        ("Subscribe", (380, 1895, 549, 1933)),
        ("1M", (956, 1937, 1017, 1979)),
        ("If you understand the conditions, you can ...", (47, 1991, 853, 2043)),
        ("My nordic year - ..", (116, 2083, 421, 2136)),
        ("Original Sound...", (499, 2087, 805, 2129)),
    ],
    "0026": [
        ("4:42AMMGA", (57, 35, 389, 75)),
        ("69", (920, 41, 985, 69)),
        ("&CapCui", (863, 637, 1079, 692)),
        ("It took me by", (441, 1129, 659, 1181)),
        ("145", (951, 1219, 1020, 1257)),
        ("2", (973, 1404, 997, 1436)),
        ("Save", (944, 1580, 1031, 1619)),
        ("Share", (932, 1756, 1039, 1800)),
        ("@Animelove...ukibakugo", (165, 1891, 635, 1943)),
        ("Subscribe", (688, 1895, 857, 1933)),
        ("4.1K", (943, 1936, 1029, 1979)),
        ("Dabihawks angst? #mha #dabi #hawks", (48, 1995, 780, 2039)),
        ("It Took Me By Surprise · Maria Mena", (79, 2088, 708, 2129)),
        ("三", (249, 2380, 291, 2423)),
    ],
    "0028": [
        ("4:42AMMGA", (57, 35, 389, 75)),
        ("0》》 器", (723, 31, 925, 80)),
        ("69", (920, 41, 977, 69)),
        ("Explain this Dutch", (157, 545, 927, 640)),
        ("371K", (941, 1195, 1032, 1232)),
        ("5,026", (937, 1373, 1037, 1416)),
        ("Save", (940, 1553, 1032, 1595)),
        ("Share", (932, 1731, 1040, 1779)),
        ("@wntdxx", (164, 1865, 349, 1920)),
        ("Subscribe", (396, 1869, 565, 1908)),
        ("666K", (940, 1915, 1032, 1953)),
        ("Where are youDutch", (47, 1968, 439, 2016)),
        ("Who's Lovin' You (neverbadagain Hoodtrap...", (77, 2060, 823, 2109)),
    ],
}


def _ocr_rows(rows: list[tuple[str, tuple[int, int, int, int]]]) -> list[Element]:
    return [
        Element(text=text, desc=text, resource_id="vision:ocr", bounds=bounds)
        for text, bounds in rows
    ]


def _pre6_els(screen: str) -> list[Element]:
    return _blank_litho_shorts() + _ocr_rows(_PRE6_OCR_ROWS[screen])


def test_pre6_screen_0018_and_0021_share_exact_stable_playback_identity():
    from robotapp.warmup.playback_proof import evaluate_playback_proof

    worker = _meta_worker()
    ids = []
    for screen in ("0018", "0021"):
        els = _pre6_els(screen)
        assert seed_steer.is_real_video_player("youtube", els, long_form=False) is True
        identity = bench.playback_identity(worker, els, long_form=False)
        assert identity == ("simpostingch", "This Superchat Is Slick It Caught Ina Off")
        ids.append(identity)
    assert ids[0] == ids[1]
    verdict = evaluate_playback_proof(
        app="youtube",
        long_form=False,
        start_identity=ids[0],
        middle_identity=ids[0],
        end_identity=ids[1],
        frames=[],
    )
    assert verdict.identity_stable is True


@pytest.mark.parametrize(
    "screen,creator,caption,forbidden",
    [
        ("0024", "@jarcce", "If you understand the conditions, you can", [
            "Finland", "My nordic year", "Original Sound",
        ]),
        ("0026", "@Animelove...ukibakugo", "Dabihawks angst? #mha #dabi #hawks", [
            "It took me by", "Maria Mena",
        ]),
        ("0028", "@wntdxx", "Where are youDutch", ["Who's Lovin' You"]),
    ],
)
def test_pre6_later_screens_exclude_in_video_text_and_bottom_marquee(screen, creator, caption, forbidden):
    els = _pre6_els(screen)
    got_creator, got_caption = _meta_worker()._extract_shorts_meta(els)
    assert got_creator == creator
    assert got_caption == caption
    assert all(bad.casefold() not in got_caption.casefold() for bad in forbidden)


def test_ocr_title_keeps_wrapped_second_line_and_drops_marquee_after_large_gap():
    els = [
        Element(text="@creator", desc="@creator", resource_id="vision:ocr", bounds=(167, 1893, 473, 1941)),
        Element(text="Wrapped title first line", desc="Wrapped title first line", resource_id="vision:ocr",
                bounds=(40, 1991, 793, 2040)),
        Element(text="continues here", desc="continues here", resource_id="vision:ocr",
                bounds=(40, 2046, 520, 2090)),
        Element(text="Original Sound...", desc="Original Sound...", resource_id="vision:ocr",
                bounds=(116, 2140, 805, 2180)),
    ]
    assert _meta_worker()._extract_shorts_meta(els) == (
        "@creator",
        "Wrapped title first line continues here",
    )


def test_ocr_single_title_row_below_creator_is_kept():
    els = [
        Element(text="@creator", desc="@creator", resource_id="vision:ocr", bounds=(167, 1893, 473, 1941)),
        Element(text="Only title row", desc="Only title row", resource_id="vision:ocr",
                bounds=(40, 1991, 793, 2040)),
    ]
    assert _meta_worker()._extract_shorts_meta(els) == ("@creator", "Only title row")


def test_non_ocr_accessibility_tree_shorts_metadata_unchanged():
    els = [
        Element(desc="@HololiveEN", bounds=(100, 1800, 500, 1860)),
        Element(resource_id=f"{YT}clips_caption_text", desc="Line one.", bounds=(40, 1991, 700, 2040)),
        Element(resource_id=f"{YT}clips_caption_text", desc="Line two", bounds=(40, 2050, 700, 2090)),
        Element(resource_id=f"{YT}clips_caption_text", desc="Original Sound...", bounds=(40, 2140, 700, 2180)),
    ]
    assert _meta_worker()._extract_shorts_meta(els) == ("@HololiveEN", "Line one. Line two Original Sound...")


def _labelled_player_without_caption() -> list[Element]:
    """Real Shorts player with some labelled controls (not a blank Litho frame) but no caption text."""
    return [
        Element(resource_id=f"{YT}reel_watch_fragment_root", bounds=(0, 108, 1080, 2196)),
        Element(resource_id=f"{YT}reel_player_overlay_root", bounds=(0, 108, 1080, 2196)),
        Element(resource_id=f"{YT}reel_watch_player", bounds=(0, 108, 1080, 2196)),
        Element(resource_id=f"{YT}reel_time_bar", bounds=(0, 0, 1080, 2460)),
        Element(resource_id=f"{YT}reel_play_pause_button", desc="Pause video", bounds=(0, 400, 1080, 1700),
                clickable=True),
        Element(desc="Like this video along with 41 other people", bounds=(930, 1450, 1040, 1540), clickable=True),
        Element(desc="Remix this Short", bounds=(930, 1700, 1040, 1790), clickable=True),
        Element(text="@hololive", bounds=(48, 1780, 640, 1840)),
    ]


def test_resolve_ocr_fills_missing_caption_on_labelled_real_player():
    a11y = _labelled_player_without_caption()
    worker = _meta_worker()
    assert seed_steer.is_youtube_blank_litho_shorts_container(a11y) is False
    assert bench.playback_identity(worker, a11y, long_form=False) is None
    screen = _BlankOcrScreen([a11y], [_valid_ocr("Hololive clip 1")])
    worker.spec = SimpleNamespace(platform="youtube")
    out = bench._resolve_youtube_shorts_elements(worker, screen, a11y)
    assert bench.playback_identity(worker, out, long_form=False) == ("hololive", "Hololive clip 1")


def test_extract_shorts_meta_clips_to_footer_caption_box_and_orders_row_left_to_right():
    els = [
        Element(bounds=(48, 1950, 888, 2004), clickable=True),
        Element(text="@hololiveEnglish", desc="@hololiveEnglish", resource_id="vision:ocr",
                bounds=(171, 1860, 496, 1903)),
        Element(text="OTLO", desc="OTLO", resource_id="vision:ocr",
                bounds=(77, 1911, 117, 1929)),
        Element(text="#prank #funny", desc="#prank #funny", resource_id="vision:ocr",
                bounds=(441, 1956, 723, 2004)),
        Element(text="Where do I apply?!", desc="Where do I apply?!", resource_id="vision:ocr",
                bounds=(47, 1957, 459, 2004)),
    ]
    assert _meta_worker()._extract_shorts_meta(els) == (
        "@hololiveEnglish",
        "Where do I apply?! #prank #funny",
    )


def test_open_channel_filter_retries_sticky_spinner_dropdown(tmp_path):
    class _StickyFilterScreen:
        def __init__(self):
            self.stage = "results"
            self.channels_taps = 0

        def size(self):
            return (1080, 2460)

        def elements(self):
            if self.stage == "results":
                return [
                    Element(text="hololive", resource_id=f"{YT}search_query", bounds=(168, 132, 672, 228)),
                    Element(desc="More options", bounds=(960, 108, 1080, 252), clickable=True),
                ]
            if self.stage == "menu":
                return [Element(text="Search filters", bounds=(528, 147, 1020, 212), clickable=True)]
            if self.stage == "sheet_all":
                return [
                    Element(text="Search filters", bounds=(108, 402, 606, 483)),
                    Element(text="Type", bounds=(180, 580, 396, 637)),
                    Element(text="All", resource_id=f"{YT}spinner_dropdown_item", bounds=(420, 537, 888, 681), clickable=True),
                    Element(text="Apply", bounds=(760, 1974, 980, 2094), clickable=True),
                ]
            if self.stage == "dropdown":
                return [
                    Element(text="All", resource_id=f"{YT}spinner_dropdown_item", bounds=(420, 537, 888, 681), clickable=True, checked=True),
                    Element(text="Channels", resource_id=f"{YT}spinner_dropdown_item", bounds=(420, 969, 888, 1113), clickable=True),
                ]
            if self.stage == "sheet_channels":
                return [
                    Element(text="Search filters", bounds=(108, 402, 606, 483)),
                    Element(text="Channels", resource_id=f"{YT}spinner_dropdown_item", bounds=(420, 537, 888, 681), clickable=True),
                    Element(text="Apply", bounds=(760, 1974, 980, 2094), clickable=True),
                ]
            return [Element(text="hololive", resource_id=f"{YT}search_query", bounds=(168, 132, 672, 228))]

        def tap(self, el):
            if el.says("More options"):
                self.stage = "menu"
            elif el.says("Search filters"):
                self.stage = "sheet_all"
            elif el.says("All"):
                self.stage = "dropdown"
            elif el.says("Channels"):
                self.channels_taps += 1
                if self.channels_taps >= 2:
                    self.stage = "sheet_channels"
            elif el.says("Apply"):
                self.stage = "filtered"

        def press_back(self):
            self.stage = "results"

    screen = _StickyFilterScreen()
    clock = SimClock(start=0.0)
    driver, _ = _make_yt_driver(screen, clock, tmp_path=tmp_path, watch_time_s=300, nsf2_long_session=True)
    worker = YouTubeWarmup(driver)
    assert worker._open_channel_filter(screen.elements(), 2460) is True
    assert screen.channels_taps == 2
    assert screen.stage == "filtered"


def test_channel_shorts_tiles_rejects_home_video_sliver_and_miniplayer():
    els = [
        Element(
            desc="DETROIT: BECOME HUMAN - 3 hours - play video",
            bounds=(936, 1465, 1080, 2176),
            clickable=True,
        ),
        Element(
            resource_id=f"{YT}floaty_bar_controls_view",
            desc="Minimized player",
            bounds=(480, 1848, 1056, 2172),
            clickable=True,
        ),
        Element(
            desc="Short 1, 100 views - play Short",
            bounds=(0, 1422, 358, 2019),
            clickable=True,
        ),
        Element(
            desc="Short covered by miniplayer, 100 views - play Short",
            bounds=(722, 1422, 1080, 2019),
            clickable=True,
        ),
    ]
    tiles = YouTubeWarmup._channel_shorts_tiles(els, 1080, 2460, 1300)
    assert [t.desc for t in tiles] == ["Short 1, 100 views - play Short"]


def test_long_session_swipes_past_in_feed_sponsored_litho_ad(tmp_path):
    class _AdInChainScreen:
        def __init__(self):
            self.state = "channel"
            self.shorts_taps = 0
            self.shorts_selected = False
            self.idx = 0
            self.swipes = 0

        def size(self):
            return (1080, 2460)

        def elements(self, *, force_ocr: bool = False):
            if self.state == "channel":
                els = [
                    Element(text="Home", bounds=(48, 1110, 192, 1254), clickable=True, selected=not self.shorts_selected),
                    Element(text="Shorts", bounds=(412, 1110, 628, 1254), clickable=True, selected=self.shorts_selected),
                ]
                if self.shorts_selected:
                    els.append(Element(desc="Tile 0 - play Short", bounds=(0, 1422, 358, 2019), clickable=True))
                else:
                    els.append(Element(desc="Long stream - play video", bounds=(936, 1465, 1080, 2176), clickable=True))
                return els
            base = _blank_litho_shorts()
            if not force_ocr:
                return base
            if self.idx == 0:
                return base + _valid_ocr("Hololive clip 1 #hololive", "@hololiveEnglish")
            if self.idx == 1:
                return base + [
                    Element(text="Sponsored · Hot Wheels", desc="Sponsored · Hot Wheels",
                            resource_id="vision:ocr", bounds=(164, 1833, 564, 1875)),
                ]
            return base + _valid_ocr("Hololive clip 2 #hololive", "@hololiveEnglish")

        def tap(self, el):
            if el.says("Shorts"):
                self.shorts_taps += 1
                if self.shorts_taps >= 2:
                    self.shorts_selected = True
            elif "Tile 0" in (el.desc or ""):
                self.state = "shorts"

        def swipe_curve(self, _plan):
            self.swipes += 1
            self.idx += 1

        def swipe_up(self):
            self.swipes += 1
            self.idx += 1

        def press_back(self):
            self.state = "channel"

    screen = _AdInChainScreen()
    clock = SimClock(start=0.0)
    driver, _ = _make_yt_driver(screen, clock, tmp_path=tmp_path, watch_time_s=900, nsf2_long_session=True)
    worker = YouTubeWarmup(driver)
    verified_state = Nsf2VerifiedLoopState(driver, target=2)
    watched = worker._watch_seed_channel_long_session(
        "hololiveenglish",
        "hololive English",
        driver.clock() + 600,
        verified_state=verified_state,
        seen_clips=set(),
    )
    assert screen.shorts_taps == 2
    assert watched == 2


def test_feed_fingerprint_ignores_youtube_elapsed_seek_seconds(tmp_path):
    frames = [
        [Element(desc="0 minutes 1 second of 0 minutes 46 seconds", bounds=(0, 1979, 1080, 2123))],
        [Element(desc="0 minutes 13 seconds of 0 minutes 46 seconds", bounds=(0, 1979, 1080, 2123))],
        [Element(desc="0 minutes 2 seconds of 0 minutes 25 seconds", bounds=(0, 1979, 1080, 2123))],
    ]
    idx = {"i": 0}
    screen = SimpleNamespace(
        size=lambda: (1080, 2460),
        elements=lambda: frames[idx["i"]],
    )
    driver, _ = _make_yt_driver(screen, SimClock(start=0.0), tmp_path=tmp_path, watch_time_s=60, nsf2_long_session=True)
    fp0 = driver._feed_fingerprint()
    idx["i"] = 1
    fp1 = driver._feed_fingerprint()
    idx["i"] = 2
    fp2 = driver._feed_fingerprint()
    assert fp0 == fp1
    assert fp1 != fp2


def test_extract_shorts_meta_drops_live_avatar_badge():
    els = [
        Element(text="@TakanashiKiara", desc="@TakanashiKiara", resource_id="vision:ocr",
                bounds=(192, 1843, 527, 1895)),
        Element(text="LIVE", desc="LIVE", resource_id="vision:ocr",
                bounds=(72, 1891, 147, 1924)),
        Element(text="enough hot takes!!!", desc="enough hot takes!!!", resource_id="vision:ocr",
                bounds=(45, 1956, 520, 1999)),
    ]
    assert _meta_worker()._extract_shorts_meta(els) == ("@TakanashiKiara", "enough hot takes!!!")


def test_long_session_skips_same_creator_sponsored_short_without_seed_drift(tmp_path):
    chains = {
        "Tile P0-0": [
            {"creator": "@hololiveEnglish", "caption": "F this Pawn #DD2DA #SPONSORED"},
            {"creator": "@hololiveEnglish", "caption": "Another sponsor #SPONSORED"},
            {"creator": "@hololiveEnglish", "caption": "Hololive clip 1 #hololive"},
        ],
    }
    clock = SimClock(start=0.0)
    screen = _YouTubeLongSessionScreen(chains=chains)
    screen.state = "channel"
    screen.shorts_tab_selected = True
    driver, events = _make_yt_driver(screen, clock, tmp_path=tmp_path, watch_time_s=900, nsf2_long_session=True)
    worker = YouTubeWarmup(driver)
    verified_state = Nsf2VerifiedLoopState(driver, target=1)
    watched = worker._watch_seed_channel_long_session(
        "hololiveenglish",
        "hololive English",
        driver.clock() + 600,
        verified_state=verified_state,
        seen_clips=set(),
    )
    assert watched == 1
    assert not any(ev.get("t") == "seed_drift" for ev in events)


def test_channel_results_match_branch_dropped_hololive_titles_above_bottom_sponsored(tmp_path):
    """YouTube 'Subscribe to ... Ch. hololive.' matches '-EN' allowlist entries even above a bottom Sponsored card."""
    els = [
        Element(desc="Go to channel", bounds=(36, 930, 252, 1146), clickable=True),
        Element(desc="Subscribe to Takanashi Kiara Ch. hololive.", bounds=(36, 1215, 528, 1335), clickable=True),
        Element(desc="View Channel", bounds=(552, 1215, 1044, 1335), clickable=True),
        Element(desc="Go to channel", bounds=(36, 1515, 252, 1731), clickable=True),
        Element(desc="Subscribe to Koseki Bijou Ch. hololive.", bounds=(36, 1767, 528, 1887), clickable=True),
        Element(desc="View Channel", bounds=(552, 1767, 1044, 1887), clickable=True),
        Element(desc="Sponsored - Demo Ad", bounds=(0, 2007, 1080, 2196), clickable=True),
    ]

    class _StaticResultsScreen:
        def size(self):
            return (1080, 2460)

        def elements(self, *, force_ocr=False):
            return list(els)

        def swipe_curve(self, _plan):
            raise AssertionError("should match channels above bottom Sponsored card without scrolling")

    clock = SimClock(start=0.0)
    driver, _ = _make_yt_driver(_StaticResultsScreen(), clock, tmp_path=tmp_path, watch_time_s=600, nsf2_long_session=True)
    worker = YouTubeWarmup(driver)
    identities = {
        "takanashikiara": "Takanashi Kiara Ch. hololive-EN",
        "kosekibijou": "Koseki Bijou Ch. hololive-EN",
    }
    matches = worker._find_channel_results(identities, filtered=True, deadline=driver.clock() + 120)
    assert [handle for handle, _ in matches] == ["takanashikiara", "kosekibijou"]
    assert not YouTubeWarmup._matches_verified_channel_name("Koseki Bijou Ch. hololive Clips", "Koseki Bijou Ch. hololive-EN")
    assert YouTubeWarmup._matches_verified_channel_name("Koseki Bijou Ch. hololive, Verified", "Koseki Bijou Ch. hololive-EN")


def test_guarded_screen_verifies_ocr_subscribe_target_and_blocks_stale_or_forbidden():
    from robotapp.human import Humanizer
    from robotapp.warmup.base import SessionCutoff

    raw_els = [
        Element(resource_id="com.google.android.youtube:id/reel_player_footer_container", bounds=(0, 1104, 1080, 2196), clickable=False),
        Element(desc="Search", bounds=(804, 120, 924, 240), clickable=True),
    ]
    sub_ocr = Element(text="Subscribe", desc="Subscribe", resource_id="vision:ocr", bounds=(555, 1895, 724, 1933), clickable=True)
    share_ocr = Element(text="Share", desc="Share", resource_id="vision:ocr", bounds=(555, 1895, 724, 1933), clickable=True)

    class _OcrRawScreen:
        def __init__(self, ocr_extra):
            self.ocr_extra = list(ocr_extra)
            self.tapped = []
            self.ocr_calls = 0
            self.human = Humanizer()

        def size(self):
            return (1080, 2460)

        def elements(self, *, force_ocr=False):
            if force_ocr:
                self.ocr_calls += 1
                return [*raw_els, *self.ocr_extra]
            return list(raw_els)

        def tap_xy(self, x, y, **_kw):
            self.tapped.append((x, y))

    # Permitted live OCR Subscribe passes after fresh force_ocr re-verification.
    raw_ok = _OcrRawScreen([sub_ocr])
    g_ok = bench.GuardedScreen(raw_ok, lambda: None, lambda *_a, **_k: None, allow_writes=True)
    g_ok.permit_write = lambda action: action == "subscribe"
    g_ok.tap(sub_ocr)
    assert raw_ok.ocr_calls == 1
    assert len(raw_ok.tapped) == 1

    # Stale OCR Subscribe (disappeared on fresh OCR) is still refused.
    raw_gone = _OcrRawScreen([])
    g_gone = bench.GuardedScreen(raw_gone, lambda: None, lambda *_a, **_k: None, allow_writes=True)
    g_gone.permit_write = lambda action: action == "subscribe"
    with pytest.raises(SessionCutoff) as exc_gone:
        g_gone.tap(sub_ocr)
    assert exc_gone.value.reason_code == "write_guard"
    assert not raw_gone.tapped

    # Forbidden OCR control (Share) appearing under target coordinate is still refused.
    raw_share = _OcrRawScreen([share_ocr])
    g_share = bench.GuardedScreen(raw_share, lambda: None, lambda *_a, **_k: None, allow_writes=True)
    g_share.permit_write = lambda action: action == "subscribe"
    with pytest.raises(SessionCutoff) as exc_share:
        g_share.tap(sub_ocr)
    assert exc_share.value.reason_code == "write_guard"
    assert not raw_share.tapped


def test_pip_not_real_player_and_check_environment_recovers_focus_overlays(tmp_path):
    from robotapp.warmup.seed_steer import is_real_video_player

    pip_els = [
        Element(resource_id="com.google.android.youtube:id/reel_recycler", bounds=(708, 1644, 1032, 2220)),
        Element(resource_id="com.google.android.youtube:id/reel_player_page_container", bounds=(708, 1644, 1032, 2220)),
        Element(desc="Pause video", resource_id="com.google.android.youtube:id/reel_play_pause_button", bounds=(798, 1860, 942, 2004), clickable=True),
        Element(text="Upload", bounds=(180, 300, 336, 303)),
        Element(text="Goroutines", bounds=(96, 1167, 310, 1216)),
    ]
    assert is_real_video_player("youtube", pip_els, long_form=False) is False

    full_els = [
        Element(resource_id="com.google.android.youtube:id/reel_recycler", bounds=(0, 108, 1080, 2052)),
        Element(resource_id="com.google.android.youtube:id/reel_player_page_container", bounds=(0, 108, 1080, 2052)),
        Element(desc="Pause video", resource_id="com.google.android.youtube:id/reel_play_pause_button", bounds=(468, 1008, 612, 1152), clickable=True),
    ]
    assert is_real_video_player("youtube", full_els, long_form=False) is True

    class _OverlayScreen:
        def __init__(self):
            self.backs = 0

        def size(self):
            return (1080, 2460)

        def elements(self, *, force_ocr=False):
            return list(full_els)

        def press_back(self):
            self.backs += 1

    clock = SimClock(start=0.0)
    screen = _OverlayScreen()
    driver, events = _make_yt_driver(screen, clock, tmp_path=tmp_path, watch_time_s=600, nsf2_long_session=True)
    driver.app_package = "com.google.android.youtube"
    started: list[tuple[str, int]] = []
    driver.phone.start_app = lambda pkg, user=0: started.append((pkg, user))
    driver.phone.fore_app = lambda: ("io.nekohasekai.sfa", 11)

    usb_els = [
        Element(text="Your Phone Is Charging. The Following Functions", bounds=(48, 1401, 1032, 1600)),
        Element(text="Cancel(8S)", resource_id="com.android.settings:id/btn_negative", bounds=(48, 2136, 1032, 2292), clickable=True),
    ]
    driver.check_environment(usb_els)
    assert driver.recovered_focus is True
    assert screen.backs == 1
    assert started[-1] == ("com.google.android.youtube", driver.spec.user)

    driver.check_environment(pip_els)
    assert driver.recovered_focus is True
    assert len(started) == 2

    launcher_els = [
        Element(desc="Folder: XOS Family", bounds=(48, 192, 540, 780)),
        Element(text="XOS Family", resource_id="com.transsion.XOSLauncher:id/folder_icon_name", bounds=(48, 690, 540, 780)),
    ]
    driver.check_environment(launcher_els)
    assert driver.recovered_focus is True
    assert len(started) == 3

    driver.check_environment(full_els)
    assert driver.recovered_focus is False
    triggers = [ev.get("trigger") for ev in events if ev.get("name") == "focus recovered"]
    assert triggers == ["usb_chooser", "youtube_pip", "launcher_foreground"]


def test_shorts_ocr_crops_fullscreen_shorts_only_and_offsets_bounds(monkeypatch):
    import numpy as np
    from robotapp.ui import U2Screen
    import robotapp.vision_screen as vs

    full_shorts = [
        Element(resource_id="com.google.android.youtube:id/reel_recycler", bounds=(0, 108, 1080, 2052)),
        Element(resource_id="com.google.android.youtube:id/reel_player_page_container", bounds=(0, 108, 1080, 2052)),
    ]
    pip_shorts = [
        Element(resource_id="com.google.android.youtube:id/reel_recycler", bounds=(708, 1644, 1032, 2220)),
        Element(resource_id="com.google.android.youtube:id/reel_player_page_container", bounds=(708, 1644, 1032, 2220)),
    ]
    channel_page = [Element(text="Shorts", resource_id="com.google.android.youtube:id/tabs_bar_text_tab_view", bounds=(48, 1111, 192, 1255))]
    assert U2Screen._shorts_ocr_y_range(full_shorts) == (0.40, 0.94)
    assert U2Screen._shorts_ocr_y_range(pip_shorts) is None
    assert U2Screen._shorts_ocr_y_range(channel_page) is None

    seen_shapes: list[tuple[int, int]] = []
    monkeypatch.setattr(vs, "capture_frame_adb", lambda *_a, **_k: (np.zeros((2460, 1080, 3), dtype=np.uint8), 10.0, "raw"))

    def fake_ocr(frame, **_kw):
        seen_shapes.append(frame.shape[:2])
        return [Element(text="@hololiveEnglish", desc="@hololiveEnglish", resource_id="vision:ocr", bounds=(170, 876, 496, 920))], 10.0

    monkeypatch.setattr(vs, "ocr_frame", fake_ocr)
    from robotapp.fake import fake_warmup_guard
    scr = object.__new__(U2Screen)
    scr.guard = fake_warmup_guard()
    scr._sync_serial = lambda: "0953925324001286"
    scr.phone = type("P", (), {"adb": "adb.exe"})()
    out = scr._ocr_elements(y_range=(0.40, 0.94))
    y0 = int(round(2460 * 0.40))
    assert seen_shapes == [(int(round(2460 * 0.94)) - y0, 1080)]
    assert out[0].bounds == (170, 876 + y0, 496, 920 + y0)


def test_watch_slice_loop_skips_detach_while_playback_proof_active(tmp_path):
    class _DetachScreen:
        def __init__(self):
            self.detached = 0

        def size(self):
            return (1080, 2460)

        def elements(self, *, force_ocr=False):
            return []

        def detach(self):
            self.detached += 1

    clock = SimClock(start=0.0)
    scr = _DetachScreen()
    driver, _ = _make_yt_driver(scr, clock, tmp_path=tmp_path, watch_time_s=600, nsf2_long_session=True)
    driver._playback_proof_active = True
    driver.watch_slice_loop(10.0)
    assert scr.detached == 0
    driver._playback_proof_active = False
    driver.watch_slice_loop(10.0)
    assert scr.detached == 1


def test_with_optional_ocr_recovers_from_recents_before_ocr(tmp_path):
    recents = [
        Element(resource_id="com.transsion.XOSLauncher:id/recent_overview_panel", bounds=(0, 0, 1080, 2460)),
        Element(desc="Clear all", resource_id="com.transsion.XOSLauncher:id/ts_btn_recents_clear", bounds=(477, 2190, 603, 2316), clickable=True),
    ]
    restored = [
        Element(text="@vtubersclips90", desc="@vtubersclips90", bounds=(312, 420, 720, 480)),
    ]

    class _RecentsScreen:
        def __init__(self):
            self.resumed = False

        def size(self):
            return (1080, 2460)

        def elements(self, *, force_ocr=False):
            return list(restored if self.resumed else recents)

    clock = SimClock(start=0.0)
    scr = _RecentsScreen()
    driver, _ = _make_yt_driver(scr, clock, tmp_path=tmp_path, watch_time_s=600, nsf2_long_session=True)
    driver.app_package = "com.google.android.youtube"
    driver.phone.fore_app = lambda: ("com.transsion.XOSLauncher", 11)
    driver.phone.start_app = lambda _pkg, _user=0: setattr(scr, "resumed", True)
    worker = YouTubeWarmup(driver)
    found, _, used_ocr = worker._with_optional_ocr(
        lambda els: next((e.text for e in els if e.text == "@vtubersclips90"), None)
    )
    assert found == "@vtubersclips90"
    assert used_ocr is False


def test_detect_non_recoverable_ignores_bare_puzzle_in_shorts_ocr_caption_but_keeps_real_captcha():
    from robotapp.fake import FakePhone, fake_warmup_guard
    from robotapp.recovery import detect_non_recoverable

    phone = FakePhone(guard=fake_warmup_guard())
    shorts_caption = [
        Element(resource_id="com.google.android.youtube:id/reel_recycler", bounds=(0, 108, 1080, 2196)),
        Element(resource_id="com.google.android.youtube:id/reel_player_page_container", bounds=(0, 108, 1080, 2196)),
        Element(text="mr puzzles got the moves lol", desc="mr puzzles got the moves lol", resource_id="vision:ocr", bounds=(45, 1992, 583, 2042)),
    ]
    assert detect_non_recoverable(phone, shorts_caption, "youtube") is None

    # Real CAPTCHA in OCR even over a player still stops.
    ocr_captcha = [
        *shorts_caption[:2],
        Element(text="Drag the slider to fit the puzzle", desc="Drag the slider to fit the puzzle", resource_id="vision:ocr", bounds=(80, 900, 900, 980)),
    ]
    hit = detect_non_recoverable(phone, ocr_captcha, "youtube")
    assert hit is not None and hit[1] == "captcha"

    # Bare "puzzle" outside a playing short-form video still stops.
    non_player = [Element(text="Complete the puzzle", desc="Complete the puzzle", resource_id="vision:ocr", bounds=(80, 900, 900, 980))]
    hit2 = detect_non_recoverable(phone, non_player, "youtube")
    assert hit2 is not None and hit2[1] == "captcha"


def test_extract_shorts_meta_canonicalizes_ocr_punctuation_and_hashtag_spacing():
    def _cap(text: str) -> tuple[str, str]:
        els = [
            Element(text="@OuroKronii", desc="@OuroKronii", resource_id="vision:ocr", bounds=(168, 1856, 435, 1906)),
            Element(text=text, desc=text, resource_id="vision:ocr", bounds=(45, 1955, 860, 2004)),
        ]
        return _meta_worker()._extract_shorts_meta(els)

    assert _cap("【Ouro Kroni】 To Cook Is To Suffer My De ..") == (
        "@OuroKronii",
        "[Ouro Kroni] To Cook Is To Suffer My De",
    )
    assert _cap("【Ouro Kroni]】 To Cook Is To Suffer My De ..") == _cap("【Ouro Kroni] To Cook Is To Suffer My De ...")
    assert _cap("Chuchuchu chuwa~#RISING酸 #biboo") == _cap("Chuchuchu chuwa~ #RISING酸 #biboo")
    assert _cap("Where do I apply?!? #prank#funny") == _cap("Where do I apply?! #prank #funny")
    assert _cap("The bread never lies @") == _cap("The bread never lies")
    assert _cap("HebiPT1@hebich #headshot") == _cap("HebiPT1 @hebich #headshot")
    assert _cap("[POLE OUTTAKES] SPEEEN !!") == _cap("[POLE OUTTAKES] SPEEEN!!")
    assert _cap("[ #Baelz1stConcert] REGALIA #") == _cap("[#Baelz1stConcert] REGALIA")
    # Distinct titles remain distinct.
    assert _cap("Hololive clip Part 1") != _cap("Hololive clip Part 2")


def test_open_channel_filter_recovers_from_gms_help_overlay_and_retries(tmp_path):
    res_screen = [
        Element(text="hololive", resource_id="com.google.android.youtube:id/search_query", bounds=(168, 132, 672, 228), clickable=True),
        Element(desc="More options", bounds=(960, 108, 1080, 252), clickable=True),
    ]
    gms_help = [
        Element(resource_id="com.google.android.gms:id/gh_help_toolbar_text", desc="Help", bounds=(168, 167, 287, 240)),
        Element(resource_id="com.google.android.gms:id/gh_home_screen_webview", bounds=(0, 300, 1080, 2340), clickable=True),
    ]
    menu_screen = [
        Element(text="Search filters", bounds=(528, 147, 1020, 212), clickable=True),
        Element(text="Help & feedback", bounds=(528, 291, 1020, 356), clickable=True),
    ]
    filter_dialog = [
        Element(resource_id="com.google.android.youtube:id/filter_dialog_content", bounds=(60, 360, 1020, 1600)),
        Element(text="Type", bounds=(180, 580, 396, 637)),
        Element(text="All", bounds=(420, 537, 888, 681), clickable=True),
        Element(text="Apply", bounds=(780, 1500, 960, 1580), clickable=True),
    ]
    spinner_open = [
        Element(text="All", bounds=(420, 537, 888, 681), clickable=True),
        Element(text="Channels", bounds=(420, 969, 888, 1113), clickable=True),
    ]
    selected_dialog = [
        Element(resource_id="com.google.android.youtube:id/filter_dialog_content", bounds=(60, 360, 1020, 1600)),
        Element(text="Channels", bounds=(420, 537, 888, 681), clickable=True),
        Element(text="Apply", bounds=(780, 1500, 960, 1580), clickable=True),
    ]
    filtered_results = [
        Element(text="hololive", resource_id="com.google.android.youtube:id/search_query", bounds=(168, 132, 672, 228), clickable=True),
    ]

    class _HelpRecoveryScreen:
        def __init__(self):
            self.backs = 0
            self.taps: list[str] = []
            self._queue = [gms_help, res_screen, menu_screen, filter_dialog, spinner_open, selected_dialog, filtered_results]
            self._cur = res_screen

        def size(self):
            return (1080, 2460)

        def elements(self, *, force_ocr=False):
            return list(self._cur)

        def tap(self, el):
            self.taps.append(el.text or el.desc)
            if self._queue:
                self._cur = self._queue.pop(0)

        def press_back(self):
            self.backs += 1
            if self._queue:
                self._cur = self._queue.pop(0)

    scr = _HelpRecoveryScreen()
    driver, events = _make_yt_driver(scr, SimClock(start=0.0), tmp_path=tmp_path, watch_time_s=120, nsf2_long_session=True)
    # 1) Base check_environment detects and recovers gms_help_overlay across all platforms.
    assert driver._detect_focus_hijack("youtube", gms_help) == "gms_help_overlay"
    assert driver._detect_focus_hijack("tiktok", gms_help) == "gms_help_overlay"
    # 2) _open_channel_filter backs out of accidental GMS Help and succeeds on retry.
    worker = YouTubeWarmup(driver)
    assert worker._open_channel_filter(res_screen, 2460) is True
    assert scr.backs >= 1
    assert "Search filters" in scr.taps and "Channels" in scr.taps and "Apply" in scr.taps


def test_youtube_optional_ocr_and_helpers_propagate_fatal_stops_without_retouch(tmp_path):
    from robotapp.adb import AdbLinkLostError
    from robotapp.errors import NeedsHuman, NonRecoverableStop, RobotError
    from robotapp.warmup.base import SessionCutoff
    from robotapp.window import LockHeld, OutsideWindow

    fatal_errors = [
        OutsideWindow("05:30 blackout"),
        LockHeld("owner lock"),
        AdbLinkLostError(["shell", "echo"], 1, "transport lost"),
        RobotError("hard robot stop"),
        NeedsHuman("captcha"),
        NonRecoverableStop("thermal", scope="phone", kind="heat"),
        SessionCutoff("main_busy", "main running"),
    ]
    for exc in fatal_errors:
        calls = {"n": 0}

        class _BoomScreen:
            def size(self):
                return (1080, 2460)

            def elements(self, *, force_ocr=False):
                calls["n"] += 1
                raise exc

        driver, _ = _make_yt_driver(_BoomScreen(), SimClock(start=0.0), tmp_path=tmp_path, watch_time_s=60)
        worker = YouTubeWarmup(driver)
        with pytest.raises(type(exc)):
            worker._with_optional_ocr(lambda _els: None)
        assert calls["n"] == 1, f"{type(exc).__name__} re-touched screen ({calls['n']} calls)"

    # Also verify _resolve_shorts_frame and _extract_shorts_meta_with_ocr propagate OutsideWindow / AdbLinkLostError.
    blank_litho = _blank_litho_shorts()
    for exc in (OutsideWindow("blackout"), AdbLinkLostError(["shell", "echo"], 1, "lost"), LockHeld("locked"), RobotError("stop")):
        class _OcrBoomScreen:
            def size(self):
                return (1080, 2460)

            def elements(self, *, force_ocr=False):
                raise exc

        driver, _ = _make_yt_driver(_OcrBoomScreen(), SimClock(start=0.0), tmp_path=tmp_path, watch_time_s=60)
        worker = YouTubeWarmup(driver)
        with pytest.raises(type(exc)):
            worker._resolve_shorts_frame(blank_litho)
        with pytest.raises(type(exc)):
            worker._extract_shorts_meta_with_ocr(blank_litho)


def test_with_optional_ocr_preserves_force_ocr_after_focus_recovery(tmp_path):
    empty_yt = [
        Element(resource_id="com.google.android.youtube:id/reel_recycler", bounds=(0, 108, 1080, 2196)),
    ]
    recents = [
        Element(resource_id="com.transsion.XOSLauncher:id/recent_overview_panel", bounds=(0, 0, 1080, 2460)),
        Element(desc="Clear all", resource_id="com.transsion.XOSLauncher:id/ts_btn_recents_clear", bounds=(477, 2190, 603, 2316), clickable=True),
    ]
    ocr_target = Element(text="@vtubersclips90", desc="@vtubersclips90", resource_id="vision:ocr", bounds=(312, 420, 720, 480))

    class _OcrRecoverScreen:
        def __init__(self):
            self.calls: list[bool] = []
            self.resumed = False

        def size(self):
            return (1080, 2460)

        def elements(self, *, force_ocr=False):
            self.calls.append(bool(force_ocr))
            if len(self.calls) == 1:
                return list(empty_yt)
            if not self.resumed:
                return list(recents)
            return [ocr_target] if force_ocr else list(empty_yt)

    scr = _OcrRecoverScreen()
    driver, _ = _make_yt_driver(scr, SimClock(start=0.0), tmp_path=tmp_path, watch_time_s=120)
    driver.app_package = "com.google.android.youtube"
    driver._resume_app_after_vpn = lambda _deadline: (setattr(scr, "resumed", True) or True)
    worker = YouTubeWarmup(driver)

    hit, els, used_ocr = worker._with_optional_ocr(
        lambda cur: next((e for e in cur if e.text == "@vtubersclips90"), None),
    )
    assert hit is not None and hit.text == "@vtubersclips90"
    assert used_ocr is True
    assert scr.calls == [False, True, True]


def test_detect_focus_hijack_ignores_video_captions_and_ocr_and_resume_failure_returns_false(tmp_path):
    from robotapp.warmup.base import WarmupSessionDriver

    yt_caption_els = [
        Element(resource_id="com.google.android.youtube:id/reel_recycler", bounds=(0, 108, 1080, 2052)),
        Element(resource_id="com.google.android.youtube:id/reel_player_page_container", bounds=(0, 108, 1080, 2052)),
        Element(text="Download", desc="Download", resource_id="com.google.android.youtube:id/button", bounds=(920, 1500, 1040, 1580)),
        Element(text="Your phone is charging while testing goroutines in Go!", resource_id="vision:ocr", bounds=(40, 1940, 860, 2010)),
        Element(text="Use USB for faster debug goroutines", resource_id="com.google.android.youtube:id/video_title", bounds=(40, 1880, 860, 1930)),
    ]
    assert WarmupSessionDriver._detect_focus_hijack("youtube", yt_caption_els) is None

    tt_caption_els = [
        Element(resource_id="com.zhiliaoapp.musically:id/desc", text="Your phone is charging and goroutines upload fast", bounds=(40, 1800, 860, 1920)),
        Element(resource_id="com.zhiliaoapp.musically:id/title", text="Download dashboard", bounds=(40, 1700, 500, 1760)),
    ]
    assert WarmupSessionDriver._detect_focus_hijack("tiktok", tt_caption_els) is None

    # Real OS / SFA surfaces still trigger cleanly.
    real_sfa = [
        Element(text="Dashboard", resource_id="io.nekohasekai.sfa:id/title", bounds=(40, 120, 400, 180)),
        Element(text="Goroutines", resource_id="io.nekohasekai.sfa:id/label", bounds=(40, 500, 300, 560)),
    ]
    assert WarmupSessionDriver._detect_focus_hijack("youtube", real_sfa) == "sfa_foreground"

    # When _resume_app_after_vpn returns False, _recover_focus_and_os_overlays returns False and emits no false recovery.
    class _StaticScreen:
        def size(self):
            return (1080, 2460)

        def elements(self, *, force_ocr=False):
            return list(real_sfa)

    driver, events = _make_yt_driver(_StaticScreen(), SimClock(start=0.0), tmp_path=tmp_path, watch_time_s=120)
    driver.app_package = "com.google.android.youtube"
    driver._resume_app_after_vpn = lambda _deadline: False
    driver.check_environment(real_sfa)
    assert driver.recovered_focus is False
    assert not any(ev.get("name") == "focus recovered" for ev in events)


def test_submit_results_query_and_u2_write_recover_from_send_keys_timeout(tmp_path):
    from robotapp.fake import fake_warmup_guard
    from robotapp.ui import U2Screen

    # 1) U2Screen._write_with_self_heal dismisses ANR via _recover_text_focus and succeeds after send_keys TimeoutError.
    written: list[str] = []

    class _AfterField:
        def set_text(self, val: str) -> None:
            written.append(val)

    class _TimeoutDev:
        def send_keys(self, _txt: str) -> None:
            raise TimeoutError("send text keys took more than 30 s")

        def __call__(self, **_kw):
            return _AfterField()

    scr = object.__new__(U2Screen)
    scr.guard = fake_warmup_guard()
    scr.device = _TimeoutDev()
    scr._editable = lambda _idx=0: object()
    scr._stream_keystrokes = lambda _f, _s: (_ for _ in ()).throw(RuntimeError("blocked"))
    scr._find_editable_without_fallback = lambda _idx=0: None
    scr._has_focused_node = lambda: False
    recover_calls = {"n": 0}

    def _recover(_idx=0):
        recover_calls["n"] += 1
        return None if recover_calls["n"] == 1 else _AfterField()

    scr._recover_text_focus = _recover
    scr._restore_ime_after_send_keys = lambda: None
    scr._write_with_self_heal("hololive", [], index=0, label="text", clear_before_send_keys=False)
    assert written == ["hololive"]
    assert recover_calls["n"] == 2

    # 2) YouTubeWarmup._submit_results_query falls back to tapping exact recent suggestion when type_text times out.
    home_els = [
        Element(desc="Search", resource_id="com.google.android.youtube:id/menu_item_view", bounds=(936, 108, 1080, 252), clickable=True),
    ]
    search_open = [
        Element(text="Search or ask YouTube", resource_id="com.google.android.youtube:id/search_edit_text", bounds=(168, 132, 666, 204), clickable=True),
        Element(text="hololive", resource_id="com.google.android.youtube:id/text", bounds=(156, 292, 744, 357), clickable=True),
    ]
    results_els = [
        Element(text="hololive", resource_id="com.google.android.youtube:id/search_query", bounds=(168, 132, 672, 228), clickable=True),
        Element(desc="More options", bounds=(960, 108, 1080, 252), clickable=True),
    ]

    class _SuggestionFallbackScreen:
        def __init__(self):
            self.stage = "home"
            self.taps: list[str] = []

        def size(self):
            return (1080, 2460)

        def elements(self, *, force_ocr=False):
            if self.stage == "home":
                return list(home_els)
            if self.stage == "search":
                return list(search_open)
            return list(results_els)

        def tap(self, el):
            self.taps.append(el.text or el.desc)
            if el.desc == "Search":
                self.stage = "search"
            elif el.text == "hololive":
                self.stage = "results"

        def type_text(self, _text: str, **_kw):
            raise TimeoutError("send text keys took more than 30 s")

    s_scr = _SuggestionFallbackScreen()
    driver, _ = _make_yt_driver(s_scr, SimClock(start=0.0), tmp_path=tmp_path, watch_time_s=120)
    worker = YouTubeWarmup(driver)
    out = worker._submit_results_query("hololive", emit_step=True)
    assert any(e.resource_id.endswith(":id/search_query") and e.text == "hololive" for e in out)
    assert "hololive" in s_scr.taps


def test_screen_locked_focus_self_heal_and_truncated_sponsored_tag(tmp_path, monkeypatch):
    from robotapp.warmup.base import WarmupSessionDriver
    from robotapp.warmup.youtube import _LITHO_AD_RE

    lock_els = [
        Element(resource_id="com.android.systemui:id/scrim_behind", bounds=(0, 0, 1080, 2460)),
        Element(resource_id="com.android.systemui:id/faceunlock_view", bounds=(400, 100, 680, 300)),
        Element(resource_id="com.android.systemui:id/notification_panel", bounds=(0, 0, 1080, 2460)),
    ]
    for platform in ("tiktok", "instagram", "youtube"):
        assert WarmupSessionDriver._detect_focus_hijack(platform, lock_els) == "screen_locked"

    woke: list[int] = []
    monkeypatch.setattr("robotapp.spaces.wake_screen_stealth", lambda _p, user_id=None, **_kw: woke.append(user_id))

    class _LockScreen:
        def size(self):
            return (1080, 2460)

        def elements(self, *, force_ocr=False):
            return list(lock_els)

    driver, events = _make_yt_driver(_LockScreen(), SimClock(start=0.0), tmp_path=tmp_path, watch_time_s=120)
    driver.app_package = "com.google.android.youtube"
    monkeypatch.setattr(driver, "_resume_app_after_vpn", lambda _deadline: True)
    assert driver._recover_focus_and_os_overlays(lock_els) is True
    assert woke == [driver.spec.user]
    assert any(ev.get("name") == "focus recovered" and ev.get("trigger") == "screen_locked" for ev in events)

    assert _LITHO_AD_RE.search("BIBO0 pawn ready to serve! 6... #sponsore") is not None















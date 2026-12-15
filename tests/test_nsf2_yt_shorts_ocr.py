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
            {"creator": "@hololiveEnglish", "caption": "Homemade pasta recipe #cooking #food"},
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
    assert abs(driver.watch_s - 36.0) < 1.0
    assert len(begin_calls) == 1
    assert any("Hololive clip 1" in text for text in begin_calls[0])
    assert not any("pasta" in text.casefold() for text in begin_calls[0])
    assert len([ev for ev in events if ev.get("t") == "seed_watch"]) == 1

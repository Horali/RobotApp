"""RED->GREEN Tier B Batch 2 regression tests: H6, H7 (+ M-C10-6c), H8, H-N9."""

from __future__ import annotations

from datetime import datetime, timedelta
from types import SimpleNamespace

import numpy as np
import pytest
from PIL import Image

from robotapp.ui import Element
from robotapp.warmup.base import SessionCutoff
from robotapp.warmup.clip_length import LiveClipLengthTracker, parse_ui_clip_len_s
from robotapp.warmup.feed_enrich import enrich_feed_niche
from robotapp.warmup.playback_proof import (
    analyze_crop_image,
    evaluate_playback_proof,
    extract_player_time_s,
)
from robotapp.window import WIB


def _scene_frame(seed: int, stage: str, ts: float):
    rng = np.random.default_rng(seed)
    arr = rng.integers(0, 255, size=(160, 160, 3), dtype=np.uint8)
    return analyze_crop_image(Image.fromarray(arr), stage=stage, ts=ts)


# ---------------------------------------------------------------------------
# H6: Caption prose "of 5 seconds" must NOT parse as len_src="ui"
# ---------------------------------------------------------------------------
def test_h6_parse_ui_clip_len_s_rejects_caption_prose_and_keeps_real_seekbars() -> None:
    for prose in (
        "best clip of 5 seconds ever!",
        "highlight of 2 minutes straight",
        "a burst of 12 seconds of laughter",
        "waiting for a pause of 1 minute 30 seconds",
    ):
        assert parse_ui_clip_len_s([prose]) is None, f"prose falsely matched ui len: {prose!r}"

    # Real Android / YouTube seekbar labels still parse accurately.
    assert parse_ui_clip_len_s(["0 minutes 0 seconds of 0 minutes 17 seconds"]) == 17.0
    assert parse_ui_clip_len_s(["1 minute, 2 seconds of 1 minute, 30 seconds"]) == 90.0
    assert parse_ui_clip_len_s(["5 seconds of 14 seconds"]) == 14.0
    assert parse_ui_clip_len_s(["0:12 / 0:45"]) == 45.0


# ---------------------------------------------------------------------------
# H7 + M-C10-6(c): XML-dump latency midpoint timestamping & stale last_tt_progress on drop to 0.0
# ---------------------------------------------------------------------------
def test_h7_xml_dump_latency_uses_midpoint_and_ig_reads_fresh_dump_clock() -> None:
    now = [0.0]

    def clock() -> float:
        return now[0]

    # IG scrubber: simulate screencap taking 1.5s, then screen.elements() taking 1.0s.
    # Real loop length is 10.0s: at t=0.0 init_ms=8000, at dump midpoint t=3.5 cur_ms=1500 -> real_len = 8.0 + 3.5 - 1.5 = 10.0s!
    # Old code used pre-screencap now_t=1.0 -> dt=1.0 -> real_len = 7.5s (skewed by 2.5s!).
    class _SlowScreen:
        def size(self):
            return (1080, 2460)

        def elements(self):
            now[0] += 1.0  # XML dump latency (1.0s)
            return [
                Element(
                    resource_id="com.instagram.android:id/scrubber",
                    text="1500",
                    desc="Seekbar",
                    bounds=(0, 2100, 1080, 2140),
                )
            ]

    class _SlowPhone:
        serial = "0953925324001286"

        def screencap_bytes(self):
            now[0] += 1.5  # screencap latency before elements()
            return b""

    init_els = [
        Element(
            resource_id="com.instagram.android:id/scrubber",
            text="8000",
            desc="Seekbar",
            bounds=(0, 2100, 1080, 2140),
        )
    ]
    tracker = LiveClipLengthTracker(_SlowPhone(), _SlowScreen(), "instagram", init_els, factor=1.0, clock=clock)
    now[0] = 1.5  # advance before sample; screencap -> 3.0, elements -> 4.0, midpoint = 3.5!
    res = tracker.sample(elapsed_s=3.5, allow_screen_read=True)
    assert res is not None
    est_s, src = res
    assert src == "loop"
    assert abs(est_s - 10.0) <= 0.2, f"expected ~10.0s using elements() midpoint, got {est_s}s"


def test_h7_mc10_6c_tiktok_vxb_drop_to_zero_clears_stale_last_tt_progress() -> None:
    now = [0.0]

    def clock() -> float:
        return now[0]

    vals = iter([0.0, 2000.0])

    class _TTScreen:
        def size(self):
            return (1080, 2460)

        def elements(self):
            v = next(vals)
            now[0] += 0.4  # dump latency
            return [Element(resource_id="com.zhiliaoapp.musically:id/vxb", text=str(v), bounds=(0, 2100, 1080, 2140))]

    phone = SimpleNamespace(serial="0953925324001286")
    init_els = [Element(resource_id="com.zhiliaoapp.musically:id/vxb", text="3000", bounds=(0, 2100, 1080, 2140))]
    tracker = LiveClipLengthTracker(phone, _TTScreen(), "tiktok", init_els, factor=1.0, clock=clock)

    # First read drops to 0.0 (below 4000 so no loop resolution yet); must clear stale last_tt_progress!
    now[0] = 2.0
    assert tracker.sample(elapsed_s=2.0, allow_screen_read=True) is None
    assert tracker.last_tt_progress is None


# ---------------------------------------------------------------------------
# H8: extract_player_time_s on rid="" YT Shorts seekbar + looped Shorts in evaluate_playback_proof
# ---------------------------------------------------------------------------
def test_h8_extract_player_time_s_reads_rid_empty_yt_shorts_seekbar() -> None:
    els = [
        Element(
            resource_id="",
            desc="0 minutes 12 seconds of 0 minutes 45 seconds",
            bounds=(0, 2120, 1080, 2180),
        ),
    ]
    assert extract_player_time_s(els) == 12.0

    # Caption prose without seekbar "<elapsed> of <total>" must still return None.
    caption_only = [
        Element(
            resource_id="com.zhiliaoapp.musically:id/desc",
            text="0 minutes 12 seconds of 0 minutes 45 seconds",
            bounds=(48, 1800, 780, 1880),
        ),
        Element(
            resource_id="",
            text="clip of 12 seconds funny",
            bounds=(48, 1800, 780, 1880),
        ),
    ]
    assert extract_player_time_s(caption_only) is None


def test_h8_evaluate_playback_proof_accepts_looped_short_and_rejects_stalled_or_longform_wrap() -> None:
    frames = [_scene_frame(11, "start", 0.0), _scene_frame(22, "middle", 3.0), _scene_frame(33, "end", 6.0)]

    # Looped Short (end_time_s < start_time_s) with real motion across all 3 frames must pass!
    v_loop = evaluate_playback_proof(
        app="youtube",
        long_form=False,
        start_identity=("@hololive", "biboo clip"),
        middle_identity=("@hololive", "biboo clip"),
        end_identity=("@hololive", "biboo clip"),
        frames=frames,
        start_time_s=9.0,
        end_time_s=2.0,
    )
    assert v_loop.verified is True, f"looped short rejected: {v_loop.reason}"
    assert v_loop.time_advanced is True

    # Identical player time (frozen seekbar) must still fail closed as player_time_stalled.
    v_same = evaluate_playback_proof(
        app="youtube",
        long_form=False,
        start_identity=("@hololive", "biboo clip"),
        middle_identity=("@hololive", "biboo clip"),
        end_identity=("@hololive", "biboo clip"),
        frames=frames,
        start_time_s=9.0,
        end_time_s=9.0,
    )
    assert v_same.verified is False and v_same.reason == "player_time_stalled"

    # Long-form YouTube video must still fail closed when end_time_s <= start_time_s.
    v_long = evaluate_playback_proof(
        app="youtube",
        long_form=True,
        start_identity=("@hololive", "concert"),
        middle_identity=("@hololive", "concert"),
        end_identity=("@hololive", "concert"),
        frames=frames,
        start_time_s=45.0,
        end_time_s=10.0,
    )
    assert v_long.verified is False and v_long.reason == "player_time_stalled"


# ---------------------------------------------------------------------------
# H-N9: feed_enrich propagates real write_guard/search_guard & doesn't starve on 20-item feeds
# ---------------------------------------------------------------------------
def test_hn9_feed_enrich_propagates_search_guard_and_protected_write_guard() -> None:
    desc = Element(
        resource_id="com.zhiliaoapp.musically:id/desc",
        text="Check out this clip …more",
        bounds=(36, 1881, 840, 1989),
        clickable=True,
    )
    els = [
        Element(resource_id="com.zhiliaoapp.musically:id/player_view", desc="Video", bounds=(0, 0, 1080, 2400)),
        Element(resource_id="com.zhiliaoapp.musically:id/title", text="plainuser", bounds=(36, 1780, 420, 1840)),
        desc,
        Element(resource_id="com.zhiliaoapp.musically:id/cqd", bounds=(724, 1935, 840, 1989)),
        Element(resource_id="com.zhiliaoapp.musically:id/like", desc="Like video. 12", bounds=(920, 1300, 1050, 1420)),
    ]

    class _RaiseScreen:
        current = els

        def __init__(self, exc: Exception) -> None:
            self._exc = exc

        def size(self):
            return (1080, 2460)

        def elements(self, **_kw):
            return els

        def tap_xy(self, x: int, y: int):
            raise self._exc

    # Real search_guard cutoff MUST propagate (never swallowed).
    with pytest.raises(SessionCutoff) as exc_s:
        enrich_feed_niche(
            "tiktok",
            _RaiseScreen(SessionCutoff("search_guard", "search control coordinate is forbidden in feed-only mode")),
            els,
            brand="vtubers",
            creator="plainuser",
            caption="Check out this clip …more",
            sleep=lambda _s: None,
            allow_tap_expand=True,
            allow_ocr=False,
        )
    assert exc_s.value.reason_code == "search_guard"

    # Protected-control write_guard MUST propagate (never swallowed).
    with pytest.raises(SessionCutoff) as exc_w:
        enrich_feed_niche(
            "tiktok",
            _RaiseScreen(SessionCutoff("write_guard", "refused a protected coordinate")),
            els,
            brand="vtubers",
            creator="plainuser",
            caption="Check out this clip …more",
            sleep=lambda _s: None,
            allow_tap_expand=True,
            allow_ocr=False,
        )
    assert exc_w.value.reason_code == "write_guard"


def test_hn9_feed_enrich_does_not_starve_expand_or_ocr_on_20_item_feed() -> None:
    t0 = datetime(2026, 12, 17, 1, 0, 0, tzinfo=WIB)
    deadline = t0 + timedelta(seconds=75)  # realistic 75s feed_reserve_s on a 20-item feed!

    desc = Element(
        resource_id="com.zhiliaoapp.musically:id/desc",
        text="Check out this clip …more",
        bounds=(36, 1881, 840, 1989),
        clickable=True,
    )
    els = [
        Element(resource_id="com.zhiliaoapp.musically:id/player_view", desc="Video", bounds=(0, 0, 1080, 2400)),
        Element(resource_id="com.zhiliaoapp.musically:id/title", text="plainuser", bounds=(36, 1780, 420, 1840)),
        desc,
        Element(resource_id="com.zhiliaoapp.musically:id/cqd", bounds=(724, 1935, 840, 1989)),
        Element(resource_id="com.zhiliaoapp.musically:id/like", desc="Like video. 12", bounds=(920, 1300, 1050, 1420)),
    ]
    expanded_els = [
        *els[:2],
        Element(
            resource_id="com.zhiliaoapp.musically:id/desc",
            text="Check out this clip #hololive #vtuber Hide",
            bounds=(36, 1780, 840, 1989),
        ),
        els[4],
    ]

    class _ExpandScreen:
        def __init__(self) -> None:
            self.tapped = False
            self.current = els

        def size(self):
            return (1080, 2460)

        def elements(self, *, force_ocr: bool = False):
            return expanded_els if self.tapped else els

        def tap_xy(self, x: int, y: int):
            self.tapped = True
            self.current = expanded_els

    sc = _ExpandScreen()
    res = enrich_feed_niche(
        "tiktok",
        sc,
        els,
        brand="vtubers",
        creator="plainuser",
        caption="Check out this clip …more",
        sleep=lambda _s: None,
        allow_tap_expand=True,
        allow_ocr=True,
        deadline=deadline,
        now=lambda: t0,
        remaining_items=20,
    )
    assert sc.tapped is True, "expand starved with 75s left on 20-item feed"
    assert res.source == "caption_expand"

    # Also verify OCR is NOT starved with 75s left on a 20-item YouTube Shorts feed!
    yt_init = [
        Element(resource_id="com.google.android.youtube:id/reel_watch_fragment_root", bounds=(0, 108, 1080, 2196)),
        Element(resource_id="com.google.android.youtube:id/reel_watch_player", bounds=(0, 108, 1080, 2196)),
        Element(resource_id="com.google.android.youtube:id/reel_play_pause_button", desc="Pause video", bounds=(400, 900, 680, 1180)),
        Element(desc="Like this video", bounds=(940, 1400, 1060, 1500), clickable=True),
        Element(text="@plainuser", desc="@plainuser", bounds=(48, 1780, 460, 1840)),
    ]
    yt_ocr = yt_init + [
        Element(resource_id="vision:ocr", text="Hololive Advent", desc="Hololive Advent", bounds=(48, 1900, 620, 1960)),
    ]

    class _YTOcrScreen:
        current = yt_init

        def __init__(self) -> None:
            self.ocr_called = False

        def size(self):
            return (1080, 2460)

        def elements(self, *, force_ocr: bool = False):
            if force_ocr:
                self.ocr_called = True
                return yt_ocr
            return yt_init

    yt_sc = _YTOcrScreen()
    res_yt = enrich_feed_niche(
        "youtube",
        yt_sc,
        yt_init,
        brand="vtubers",
        creator="@plainuser",
        caption="",
        sleep=lambda _s: None,
        allow_tap_expand=False,
        allow_ocr=True,
        deadline=deadline,
        now=lambda: t0,
        remaining_items=20,
    )
    assert yt_sc.ocr_called is True, "OCR starved with 75s left on 20-item YT feed"
    assert res_yt.source == "local_ocr"

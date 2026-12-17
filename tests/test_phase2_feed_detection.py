"""Comprehensive Phase 2 tests for FEED niche detection, enrichment, and cold user launch."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from robotapp import adb as adb_mod
from robotapp.adb import AdbLinkLostError, AdbPhone
from robotapp.errors import NeedsHuman, NonRecoverableStop
from robotapp.fake import fake_guard
from robotapp.ui import Element
from robotapp.warmup import creators, feed_enrich, niche_extract
from robotapp.warmup.base import SessionCutoff
from robotapp.warmup.feed_enrich import (
    _collapse_expanded_caption,
    _recover_if_left_player,
    caption_expand_tap_point,
    element_is_safe_to_tap,
    enrich_feed_niche,
    find_caption_expand_target,
    point_is_safe_to_tap,
    should_run_feed_ocr,
)
from robotapp.warmup.instagram import InstagramWarmup, reel_metadata
from robotapp.warmup.niche_extract import (
    NicheSignals,
    _tt_sound_owned_by_creator,
    extract_niche_signals,
    merge_niche_signals,
)
from robotapp.warmup.plan import split_camel_text
from robotapp.warmup.tiktok import TikTokWarmup
from robotapp.warmup.youtube import YouTubeWarmup
from robotapp.window import LockHeld, OutsideWindow

IG_PKG = "com.instagram.android"
TT_PKG = "com.zhiliaoapp.musically"
YT_PKG = "com.google.android.youtube"


def _ig_el(rid: str, **kwargs) -> Element:
    return Element(resource_id=f"{IG_PKG}:id/{rid}", **kwargs)


def _tt_el(rid: str, **kwargs) -> Element:
    return Element(resource_id=f"{TT_PKG}:id/{rid}", **kwargs)


def _yt_el(rid: str, **kwargs) -> Element:
    return Element(resource_id=f"{YT_PKG}:id/{rid}", **kwargs)


def _ig_player_chrome(author: str = "plaincreator", *, video_bottom: int = 2150) -> list[Element]:
    return [
        _ig_el(
            "clips_viewer_container",
            desc=f"Reel by {author}. Double tap to play or pause.",
            bounds=(0, 0, 1080, 2150),
        ),
        _ig_el("clips_video_container", bounds=(0, 0, 1080, video_bottom)),
        _ig_el("like_button", desc="Like", bounds=(940, 1400, 1060, 1500), clickable=True),
        _ig_el("clips_author_username", text=author, bounds=(48, 1780, 440, 1840)),
    ]


def _tt_player_chrome(title: str = "Plain Creator") -> list[Element]:
    return [
        _tt_el("player_view", desc="Video", bounds=(0, 0, 1080, 2150)),
        Element(desc="Like video. 120 likes", bounds=(940, 1300, 1060, 1400), clickable=True),
        _tt_el("title", text=title, bounds=(48, 1720, 460, 1775)),
    ]


def _yt_shorts_chrome(handle: str = "@plaincreator") -> list[Element]:
    return [
        _yt_el("reel_watch_fragment_root", bounds=(0, 108, 1080, 2196)),
        _yt_el("reel_player_overlay_root", bounds=(0, 108, 1080, 2196)),
        _yt_el("reel_watch_player", bounds=(0, 108, 1080, 2196)),
        _yt_el("reel_play_pause_button", desc="Pause video", bounds=(400, 900, 680, 1180)),
        Element(desc="Like this video", bounds=(940, 1400, 1060, 1500), clickable=True),
        Element(text=handle, desc=handle, bounds=(48, 1780, 460, 1840)),
    ]


class _ScriptedFeedScreen:
    """Interactive screen mock (not named FakeScreen/CapturedScreen/XmlReplayScreen)."""

    def __init__(
        self,
        frames: list[list[Element]],
        *,
        ocr_frames: list[list[Element]] | None = None,
        screen_size: tuple[int, int] = (1080, 2460),
        advance_on_tap: bool = True,
        write_guard_fail_on_forbidden: bool = False,
    ) -> None:
        self._frames = [list(f) for f in frames]
        self._ocr_frames = [list(f) for f in (ocr_frames or [])]
        self._idx = 0
        self._ocr_idx = 0
        self._size = screen_size
        self._advance_on_tap = advance_on_tap
        self._write_guard_fail_on_forbidden = write_guard_fail_on_forbidden
        self.taps: list[Element] = []
        self.tap_xys: list[tuple[int, int]] = []
        self.back_calls = 0
        self.elements_calls = 0
        self.ocr_calls = 0

    def size(self) -> tuple[int, int]:
        return self._size

    def elements(self, *, force_ocr: bool = False) -> list[Element]:
        if force_ocr:
            self.ocr_calls += 1
            if self._ocr_frames:
                frame = self._ocr_frames[min(self._ocr_idx, len(self._ocr_frames) - 1)]
                self._ocr_idx += 1
                return list(frame)
            return list(self._frames[min(self._idx, len(self._frames) - 1)])
        self.elements_calls += 1
        frame = self._frames[min(self._idx, len(self._frames) - 1)]
        if self._idx + 1 < len(self._frames):
            self._idx += 1
        return list(frame)

    def tap(self, el: Element) -> None:
        if self._write_guard_fail_on_forbidden:
            rid = el.resource_id.rsplit("/", 1)[-1]
            lbl = (el.text or el.desc or "").strip().casefold()
            if rid == "inline_follow_button" or lbl.startswith("follow"):
                raise AssertionError(f"write_guard tripped on forbidden tap: {el!r}")
        self.taps.append(el)
        if self._advance_on_tap and self._idx + 1 < len(self._frames):
            # elements() already advances after each read; keep index within bounds.
            pass

    def tap_xy(self, x: int, y: int) -> None:
        self.tap_xys.append((x, y))

    def press_back(self) -> None:
        self.back_calls += 1


# ---------------------------------------------------------------------------
# 1. CamelCase splitting, glued handles, and false-hit traps
# ---------------------------------------------------------------------------


def test_split_camel_text_preserves_ascii_boundaries_and_non_ascii() -> None:
    assert split_camel_text("@KikiraraVivi") == "@Kikirara Vivi"
    assert split_camel_text("InaIsBack!AndNerissaAndKiara") == "Ina Is Back!And Nerissa And Kiara"
    assert split_camel_text("chaninterruptsFuwawa") == "chaninterrupts Fuwawa"
    assert split_camel_text("IShowSpeed") == "I Show Speed"
    assert split_camel_text("SkiiMaskTimmy") == "Skii Mask Timmy"
    assert split_camel_text("白上フブキ") == "白上フブキ"


@pytest.mark.parametrize(
    "sample",
    [
        "@KikiraraVivi",
        "InaIsBack!AndNerissaAndKiara",
        "chaninterruptsFuwawa",
        "@holoen_erbloodflame",
        "bipsquamp",
    ],
)
def test_camel_and_glued_vtuber_positives(sample: str) -> None:
    assert creators.is_niche(sample, "vtubers"), f"Expected VTuber match for {sample!r}"
    assert creators.niche_reason(sample, "vtubers")


def test_ishowspeed_and_skiimasktimmy_preserved_for_own_brands_not_vtubers() -> None:
    assert creators.is_niche("IShowSpeed IRL stream", "speed", creator_handle="IShowSpeed")
    assert creators.is_niche("SkiiMaskTimmy clutch", "timmy", creator_handle="SkiiMaskTimmy")
    assert not creators.is_niche("IShowSpeed IRL stream", "vtubers", creator_handle="IShowSpeed")
    assert not creators.is_niche("SkiiMaskTimmy clutch", "vtubers", creator_handle="SkiiMaskTimmy")


@pytest.mark.parametrize(
    "trap",
    [
        "2kd_zeta",
        "viviendoconrae",
        "bouquets_by.elizabeth",
        "cccliyay",
        "oregoncoastaquarium",
        "carly_siko",
        "fashion",
        "moca_bunny",
        "hellobeacon",
        "taotan cos",
        "kenzzlauren",
        "kenzzlauren Vermont",
    ],
)
def test_vtuber_false_hit_traps_rejected(trap: str) -> None:
    assert not creators.is_niche(trap, "vtubers", creator_handle=trap), f"Unexpected false hit: {trap!r}"
    assert creators.niche_reason(trap, "vtubers", creator_handle=trap) == ""


# ---------------------------------------------------------------------------
# 2. OCR-only fuzzy matching & YouTube CTA watermark rejection
# ---------------------------------------------------------------------------


def test_auto_compound_roots_includes_glued_multiword_keywords() -> None:
    vt_entry = creators._brand_entry("vtubers")
    assert vt_entry is not None
    roots = creators._auto_compound_roots(vt_entry)
    assert "kikiraravivi" in roots
    assert "hololiveenglish" in roots
    assert "phaseconnect" in roots


@pytest.mark.parametrize(
    ("ocr_text", "expected_reason"),
    [
        ("BIBo0", "ocr:fuzzy:biboo"),
        ("H0l0live", "ocr:fuzzy:hololive"),
        ("ho1olive", "ocr:fuzzy:hololive"),
        ("Big BIBo0 moment on stream", "ocr:fuzzy:biboo"),
    ],
)
def test_ocr_fuzzy_matching_hits_only_in_ocr_text(ocr_text: str, expected_reason: str) -> None:
    assert creators.niche_reason("", "vtubers", ocr_text=ocr_text) == expected_reason
    assert creators.is_niche("", "vtubers", ocr_text=ocr_text)


@pytest.mark.parametrize("text_only", ["BIBo0", "H0l0live", "ho1olive"])
def test_ocr_fuzzy_tokens_do_not_match_non_ocr_text(text_only: str) -> None:
    assert creators.niche_reason(text_only, "vtubers") == ""
    assert not creators.is_niche(text_only, "vtubers")


@pytest.mark.parametrize("bad_ocr", ["", "0123", "101", "ho10", "h0l0", "v1b3", "100%", "hello world", "b00b00"])
def test_ocr_fuzzy_rejects_short_or_generic_strings(bad_ocr: str) -> None:
    vt_entry = creators._brand_entry("vtubers")
    assert vt_entry is not None
    assert creators._ocr_fuzzy_hit(bad_ocr, vt_entry) == ""
    assert creators.niche_reason("", "vtubers", ocr_text=bad_ocr) == ""


def test_ocr_fuzzy_disabled_for_non_vtuber_brands() -> None:
    assert creators.niche_reason("", "speed", ocr_text="BIBo0 H0l0live") == ""
    assert creators.niche_reason("", "g2g", ocr_text="BIBo0 H0l0live") == ""


def test_yt_upper_frame_cta_watermark_stripped_and_never_creator_handle() -> None:
    els = [
        Element(
            text="Subscribe to @itsredeofficial",
            desc="Subscribe to @itsredeofficial",
            resource_id="vision:ocr",
            bounds=(120, 360, 740, 420),
        ),
        Element(
            text="Follow @hololive_fan",
            desc="Follow @hololive_fan",
            resource_id="vision:ocr",
            bounds=(120, 440, 680, 500),
        ),
        Element(
            text="Kobo Kanaeru moment",
            desc="Kobo Kanaeru moment",
            resource_id="vision:ocr",
            bounds=(120, 520, 720, 580),
        ),
        Element(
            text="Weekend vlog",
            desc="Weekend vlog",
            resource_id="vision:ocr",
            bounds=(48, 1860, 620, 1920),
        ),
    ]
    sig = extract_niche_signals("youtube", els, creator="", caption="Weekend vlog", screen_size=(1080, 2460))
    assert "@itsredeofficial" not in sig.handles
    assert "@hololive_fan" not in sig.handles
    assert sig.primary_handle == ""
    assert "itsredeofficial" not in sig.ocr_text.casefold()
    assert "hololive_fan" not in sig.ocr_text.casefold()
    assert "Kobo Kanaeru moment" in sig.ocr_text
    assert creators.niche_reason(sig.text, "vtubers", creator_handle=sig.primary_handle, ocr_text=sig.ocr_text) == "ocr:kw:kobo kanaeru"

    # Also verify _extract_shorts_meta prefers lower handle over upper @itsredeofficial.
    worker = object.__new__(YouTubeWarmup)
    worker.screen = SimpleNamespace(size=lambda: (1080, 2460))
    els_with_lower = els + [
        Element(text="@kyrosmellz", desc="@kyrosmellz", resource_id="vision:ocr", bounds=(48, 1780, 420, 1835)),
    ]
    creator, _ = worker._extract_shorts_meta(els_with_lower)
    assert creator == "@kyrosmellz"


# ---------------------------------------------------------------------------
# 3. TikTok _extract_meta & _extract_tiktok_signals
# ---------------------------------------------------------------------------


def test_tt_extract_meta_excludes_repost_subtitles_and_noise_ids() -> None:
    worker = object.__new__(TikTokWarmup)
    worker.screen = SimpleNamespace(size=lambda: (1080, 2460))
    els = [
        _tt_el("tv_upvote", text="Doron's World reposted", bounds=(48, 1660, 600, 1705)),
        _tt_el("title", text="Plain Creator", bounds=(48, 1720, 420, 1775)),
        _tt_el("dvc", text="Subtitle hololive", bounds=(48, 1785, 620, 1835)),
        _tt_el("po6", text="Pinned sticker", bounds=(48, 1840, 520, 1890)),
        _tt_el("ptm", text="original sound - hololive_en", bounds=(48, 1900, 620, 1950)),
        _tt_el("tv_label", text="Photo", bounds=(48, 1955, 300, 2000)),
        Element(text="Real fallback caption", bounds=(48, 1800, 650, 1850)),
    ]
    creator, caption = worker._extract_meta(els)
    assert creator == "Plain Creator"
    assert caption == "Real fallback caption"
    for noise in ("reposted", "Subtitle", "Pinned", "original sound", "Photo"):
        assert noise not in caption


def test_tt_signals_guard_mismatched_psc_ownership() -> None:
    els = [
        _tt_el("title", text="rachellereyes", bounds=(48, 1720, 420, 1775)),
        _tt_el("desc", text="Cute puppy day out", bounds=(48, 1790, 720, 1850)),
        _tt_el("psc", desc="original sound - hololive_en by hololive English", bounds=(48, 1920, 780, 1970)),
    ]
    sig = extract_niche_signals("tiktok", els, creator="rachellereyes", caption="Cute puppy day out")
    assert sig.primary_handle == "rachellereyes"
    assert "hololive_en" not in sig.handles
    assert sig.audio == ""
    reason = creators.niche_reason(sig.text, "vtubers", creator_handle=sig.primary_handle)
    assert reason == ""


def test_tt_signals_keep_owned_psc_collab_subtitles_and_landscape() -> None:
    els = [
        _tt_el("title", text="hololiveDreams English Account", bounds=(48, 1720, 680, 1775)),
        _tt_el("desc", text="Clip of the week", bounds=(48, 1790, 720, 1850)),
        _tt_el("psc", desc="original sound - hololivedreams_en_ by hololiveDreams", bounds=(48, 1920, 780, 1970)),
        _tt_el("elt", text="Kobo Kanaeru", bounds=(48, 1860, 420, 1905)),
        _tt_el("dvc", text="funny subtitle line", bounds=(48, 1600, 620, 1650)),
        _tt_el("jc4", desc="Full screen", bounds=(420, 1320, 660, 1390)),
    ]
    sig = extract_niche_signals("tiktok", els, creator="hololiveDreams English Account", caption="Clip of the week")
    assert "hololivedreams_en_" in sig.handles
    assert "hololivedreams_en_ by hololiveDreams" in sig.audio
    assert "Kobo Kanaeru" in sig.extra
    assert "funny subtitle line" in sig.extra
    assert sig.landscape is True
    assert creators.is_niche(sig.text, "vtubers", creator_handle=sig.primary_handle)


# ---------------------------------------------------------------------------
# 4. Instagram _extract_meta & _extract_instagram_signals
# ---------------------------------------------------------------------------


def test_ig_extract_meta_uses_reel_metadata_and_fallback_rejects_noise() -> None:
    clean_els = _ig_player_chrome("plaincreator") + [
        _ig_el("clips_caption_text", text="Fresh matcha latte… see more", bounds=(48, 1920, 820, 1980)),
    ]
    assert reel_metadata(clean_els) == ("plaincreator", "Fresh matcha latte")

    worker = object.__new__(InstagramWarmup)
    worker.screen = SimpleNamespace(size=lambda: (1080, 2460))
    assert worker._extract_meta(clean_els) == ("plaincreator", "Fresh matcha latte")

    # Fallback path (e.g. non-player elements where reel_metadata returns ("", ""))
    fallback_els = [
        _ig_el("clips_author_username", text="plaincreator", bounds=(48, 1780, 440, 1840)),
        Element(text="Followed by kobokanaeru", bounds=(48, 1720, 620, 1765)),
        Element(text="Template from hololive_official", bounds=(48, 1850, 680, 1895)),
        Element(text="0.45", bounds=(48, 1900, 180, 1940)),
        Element(text="Cooking pasta tonight", bounds=(48, 1950, 680, 2000)),
    ]
    f_creator, f_caption = worker._extract_meta(fallback_els)
    assert f_creator == "plaincreator"
    assert f_caption == "Cooking pasta tonight"


def test_ig_signals_followed_by_hint_only_topic_pill_meta_ai_filter_and_landscape() -> None:
    els = _ig_player_chrome("plainchef", video_bottom=1150) + [
        Element(text="hololive highlights", bounds=(120, 1680, 620, 1730)),  # topic pill above author
        Element(text="Meta AI", bounds=(120, 1735, 380, 1775)),  # should be filtered from topic & audio
        Element(text="Followed by kobokanaeru", bounds=(48, 1845, 580, 1885)),
        Element(desc="Meta AI", bounds=(160, 1855, 520, 1900)),
        _ig_el("clips_caption_text", text="Evening kitchen prep", bounds=(48, 1920, 820, 1980)),
    ]
    sig = extract_niche_signals("instagram", els, screen_size=(1080, 2460))
    assert sig.landscape is True
    assert sig.audio == ""
    assert sig.search_topic == "hololive highlights"
    assert sig.hints == ("followed_by:kobokanaeru",)

    # Verify Followed by goes ONLY into hints and NEVER into text when topic pill is absent.
    els_no_pill = _ig_player_chrome("plainchef", video_bottom=1900) + [
        Element(text="Followed by kobokanaeru", bounds=(48, 1845, 580, 1885)),
        _ig_el("clips_caption_text", text="Evening kitchen prep", bounds=(48, 1920, 820, 1980)),
    ]
    sig_no_pill = extract_niche_signals("instagram", els_no_pill, screen_size=(1080, 2460))
    assert sig_no_pill.landscape is False
    assert sig_no_pill.hints == ("followed_by:kobokanaeru",)
    assert "kobokanaeru" not in sig_no_pill.text.casefold()
    assert not creators.is_niche(sig_no_pill.text, "vtubers", creator_handle=sig_no_pill.primary_handle)


# ---------------------------------------------------------------------------
# 5. merge_niche_signals
# ---------------------------------------------------------------------------


def test_merge_niche_signals_preserves_audio_display_name_and_late_vp6() -> None:
    base = NicheSignals(
        handles=("cakalanq",),
        display_name="Cakalanq Official",
        audio="Kobo Kanaeru - Mantra Hujan",
        caption="Short preview…",
        landscape=True,
        truncated=True,
    )
    expanded = NicheSignals(
        handles=("cakalanq",),
        display_name="",
        audio="",
        search_topic="hololive indonesia",
        caption="Short preview full caption featuring Kobo Kanaeru #hololive",
        truncated=False,
    )
    merged = merge_niche_signals(base, expanded)
    assert merged.display_name == "Cakalanq Official"
    assert merged.audio == "Kobo Kanaeru - Mantra Hujan"
    assert merged.search_topic == "hololive indonesia"
    assert merged.caption == "Short preview full caption featuring Kobo Kanaeru #hololive"
    assert merged.landscape is True
    assert merged.truncated is False


# ---------------------------------------------------------------------------
# 6. feed_enrich.enrich_feed_niche (a - g) & safety helpers
# ---------------------------------------------------------------------------


def test_enrich_a_initial_match_zero_taps_zero_ocr() -> None:
    els = _tt_player_chrome("Kobo Kanaeru") + [
        _tt_el("desc", text="Morning karaoke stream #hololive", bounds=(48, 1790, 780, 1850)),
    ]
    screen = _ScriptedFeedScreen([els])
    res = enrich_feed_niche(
        "tiktok",
        screen,
        els,
        brand="vtubers",
        creator="Kobo Kanaeru",
        caption="Morning karaoke stream #hololive",
        sleep=lambda _s: None,
    )
    assert res.source == "initial"
    assert res.reason
    assert res.settled is False
    assert res.caption_expanded is False
    assert res.ocr_used is False
    assert screen.taps == []
    assert screen.ocr_calls == 0
    assert screen.elements_calls == 0


def test_enrich_b_ig_see_more_only_settles_without_tap_or_ocr() -> None:
    initial_els = _ig_player_chrome("plaincreator") + [
        _ig_el("clips_caption_component", bounds=(48, 1900, 820, 2000)),
        Element(text="See more", bounds=(48, 1920, 260, 1980), clickable=True),
    ]
    settled_els = _ig_player_chrome("plaincreator") + [
        _ig_el("clips_caption_component", bounds=(48, 1900, 820, 2000)),
        _ig_el("clips_caption_text", text="Acoustic cover of Suisei song #hololive", bounds=(48, 1920, 820, 1980)),
    ]
    screen = _ScriptedFeedScreen([settled_els])
    slept: list[float] = []
    res = enrich_feed_niche(
        "instagram",
        screen,
        initial_els,
        brand="vtubers",
        creator="plaincreator",
        caption="",
        sleep=slept.append,
    )
    assert res.source == "settle"
    assert res.settled is True
    assert res.caption_expanded is False
    assert res.ocr_used is False
    assert res.reason == "compound:hololive"
    assert screen.taps == []
    assert screen.ocr_calls == 0
    assert slept == [0.6]


def test_enrich_c_tiktok_and_ig_caption_expand_reveals_niche_and_collapses() -> None:
    # TikTok: truncated "...more"
    tt_initial = _tt_player_chrome("clipper_one") + [
        _tt_el("desc", text="Wait for the ending…more", bounds=(48, 1790, 780, 1850), clickable=True),
        _tt_el("ptm", text="Cool Remix Audio", bounds=(48, 1920, 620, 1970)),
    ]
    tt_expanded = _tt_player_chrome("clipper_one") + [
        _tt_el("desc", text="Wait for the ending Kobo Kanaeru #hololive", bounds=(48, 1400, 780, 1850)),
        Element(text="Hide", bounds=(48, 1860, 220, 1910), clickable=True),
    ]
    tt_screen = _ScriptedFeedScreen([tt_expanded])
    tt_res = enrich_feed_niche(
        "tiktok",
        tt_screen,
        tt_initial,
        brand="vtubers",
        creator="clipper_one",
        caption="Wait for the ending…more",
        sleep=lambda _s: None,
    )
    assert tt_res.source == "caption_expand"
    assert tt_res.caption_expanded is True
    assert tt_res.ocr_used is False
    assert "Cool Remix Audio" in tt_res.signals.audio
    assert "hololive" in tt_res.caption.casefold()
    assert tt_screen.tap_xys == [(725, 1835), (134, 1885)]  # expand tap + Hide collapse tap

    # Instagram: cakalanq truncated "…" revealing Kobo Kanaeru #hololive, collapsing via upper video tap
    ig_initial = _ig_player_chrome("cakalanq") + [
        _ig_el("clips_caption_component", bounds=(48, 1900, 820, 2000)),
        Element(text="Late night edit…", bounds=(48, 1910, 760, 1980), clickable=True),
    ]
    ig_expanded = _ig_player_chrome("cakalanq") + [
        _ig_el("clips_caption_component", bounds=(48, 1200, 820, 2000)),
        _ig_el("clips_caption_text", text="Late night edit Kobo Kanaeru #hololive", bounds=(48, 1220, 820, 1980)),
    ]
    ig_screen = _ScriptedFeedScreen([ig_expanded])
    ig_res = enrich_feed_niche(
        "instagram",
        ig_screen,
        ig_initial,
        brand="vtubers",
        creator="cakalanq",
        caption="Late night edit…",
        sleep=lambda _s: None,
    )
    assert ig_res.source == "caption_expand"
    assert ig_res.caption_expanded is True
    assert "kobo kanaeru" in ig_res.caption.casefold()
    assert ig_screen.tap_xys == [(368, 1945), (540, 590)]  # expand tap + modal scrim collapse tap


def test_enrich_d_unsafe_caption_refuses_tap_and_falls_through_to_ocr() -> None:
    # Case 1: caption text starts with "Follow my twitch…more"
    follow_cap = _tt_el("desc", text="Follow my twitch…more", bounds=(48, 1790, 780, 1850), clickable=True)
    els_follow_text = _tt_player_chrome("stream_clip") + [follow_cap]
    screen1 = _ScriptedFeedScreen(
        [els_follow_text],
        ocr_frames=[
            els_follow_text + [
                Element(text="Kobo Kanaeru", desc="Kobo Kanaeru", resource_id="vision:ocr", bounds=(120, 520, 620, 580)),
            ]
        ],
        write_guard_fail_on_forbidden=True,
    )
    assert find_caption_expand_target("tiktok", els_follow_text, (1080, 2460)) is follow_cap
    assert element_is_safe_to_tap(screen1, els_follow_text, follow_cap) is False
    res1 = enrich_feed_niche(
        "tiktok",
        screen1,
        els_follow_text,
        brand="vtubers",
        creator="stream_clip",
        caption="Follow my twitch…more",
        sleep=lambda _s: None,
    )
    assert screen1.taps == []
    assert res1.caption_expanded is False
    assert res1.source == "local_ocr"
    assert res1.ocr_used is True
    assert res1.reason == "ocr:kw:kobo kanaeru"

    # Case 2: safe-looking caption overlaps inline_follow_button
    overlap_cap = Element(text="Check this out…", bounds=(48, 1910, 760, 1980), clickable=True)
    els_overlap = _ig_player_chrome("plaincreator") + [
        _ig_el("clips_caption_component", bounds=(48, 1900, 820, 2000)),
        overlap_cap,
        _ig_el("inline_follow_button", desc="Follow plaincreator", bounds=(640, 1905, 860, 1975), clickable=True),
    ]
    screen2 = _ScriptedFeedScreen(
        [els_overlap],
        ocr_frames=[
            els_overlap + [
                Element(text="BIBo0", desc="BIBo0", resource_id="vision:ocr", bounds=(180, 620, 540, 680)),
            ]
        ],
        write_guard_fail_on_forbidden=True,
    )
    assert element_is_safe_to_tap(screen2, els_overlap, overlap_cap) is False
    res2 = enrich_feed_niche(
        "instagram",
        screen2,
        els_overlap,
        brand="vtubers",
        creator="plaincreator",
        caption="Check this out…",
        sleep=lambda _s: None,
    )
    assert screen2.taps == []
    assert res2.source == "local_ocr"
    assert res2.ocr_used is True
    assert res2.reason == "ocr:fuzzy:biboo"


def test_enrich_e_caption_tap_leaving_player_self_heals_via_press_back() -> None:
    initial = _tt_player_chrome("plaincreator") + [
        _tt_el("desc", text="Look closely…more", bounds=(48, 1790, 780, 1850), clickable=True),
    ]
    left_player_profile = [
        _tt_el("tf5", text="10 Following | 200 Followers", bounds=(48, 400, 720, 460)),
        Element(text="Videos", bounds=(48, 600, 260, 650)),
        Element(text="Followers", bounds=(300, 600, 540, 650)),
    ]
    recovered_player = _tt_player_chrome("plaincreator") + [
        _tt_el("desc", text="Look closely…more", bounds=(48, 1790, 780, 1850), clickable=True),
    ]
    screen = _ScriptedFeedScreen([left_player_profile, recovered_player])
    res = enrich_feed_niche(
        "tiktok",
        screen,
        initial,
        brand="vtubers",
        creator="plaincreator",
        caption="Look closely…more",
        allow_ocr=False,
        sleep=lambda _s: None,
    )
    assert screen.tap_xys == [(725, 1835)]
    assert screen.back_calls == 1
    assert res.source == "none"
    assert res.caption_expanded is False
    assert any(e.resource_id.endswith(":id/player_view") for e in res.elements)


def test_enrich_f_landscape_and_sparse_triggers_local_ocr() -> None:
    # Landscape IG reel with generic long caption triggers should_run_feed_ocr and local_ocr
    ig_landscape = _ig_player_chrome("plaincreator", video_bottom=1100) + [
        _ig_el("clips_caption_text", text="A very long generic non niche description here", bounds=(48, 1920, 820, 1980)),
    ]
    sig = extract_niche_signals("instagram", ig_landscape, screen_size=(1080, 2460))
    assert should_run_feed_ocr("instagram", sig, ig_landscape, expanded=True) is True

    screen = _ScriptedFeedScreen(
        [ig_landscape],
        ocr_frames=[
            ig_landscape + [
                Element(text="Kobo Kanaeru", desc="Kobo Kanaeru", resource_id="vision:ocr", bounds=(120, 500, 640, 560)),
            ]
        ],
    )
    res = enrich_feed_niche(
        "instagram",
        screen,
        ig_landscape,
        brand="vtubers",
        creator="plaincreator",
        caption="A very long generic non niche description here",
        sleep=lambda _s: None,
    )
    assert screen.ocr_calls == 1
    assert res.source == "local_ocr"
    assert res.ocr_used is True
    assert res.reason == "ocr:kw:kobo kanaeru"

    # Sparse unmatched TikTok item catches fuzzy OCR "BIBo0"
    tt_sparse = _tt_player_chrome("plaincreator") + [
        _tt_el("desc", text="lol", bounds=(48, 1790, 220, 1850)),
    ]
    tt_screen = _ScriptedFeedScreen(
        [tt_sparse],
        ocr_frames=[
            tt_sparse + [
                Element(text="BIBo0", desc="BIBo0", resource_id="vision:ocr", bounds=(150, 540, 500, 600)),
            ]
        ],
    )
    tt_res = enrich_feed_niche(
        "tiktok",
        tt_screen,
        tt_sparse,
        brand="vtubers",
        creator="plaincreator",
        caption="lol",
        sleep=lambda _s: None,
    )
    assert tt_res.source == "local_ocr"
    assert tt_res.ocr_used is True
    assert tt_res.reason == "ocr:fuzzy:biboo"


def test_enrich_g_ad_or_search_screen_during_ocr_is_discarded_safely() -> None:
    yt_initial = _yt_shorts_chrome("@plaincreator") + [
        Element(text="Fun video", bounds=(48, 1860, 420, 1920)),
    ]
    ocr_ad = _yt_shorts_chrome("@plaincreator") + [
        Element(text="Sponsored", desc="Sponsored", bounds=(48, 1680, 320, 1730)),
        Element(text="Kobo Kanaeru", desc="Kobo Kanaeru", resource_id="vision:ocr", bounds=(120, 420, 640, 480)),
    ]
    screen_ad = _ScriptedFeedScreen([yt_initial], ocr_frames=[ocr_ad])
    res_ad = enrich_feed_niche(
        "youtube",
        screen_ad,
        yt_initial,
        brand="vtubers",
        creator="@plaincreator",
        caption="Fun video",
        sleep=lambda _s: None,
    )
    assert screen_ad.ocr_calls == 1
    assert res_ad.source == "none"
    assert res_ad.reason == ""
    assert res_ad.ocr_used is False

    ocr_search = _yt_shorts_chrome("@plaincreator") + [
        _yt_el("search_query", text="hololive", bounds=(168, 132, 672, 228)),
        Element(text="Kobo Kanaeru", desc="Kobo Kanaeru", resource_id="vision:ocr", bounds=(120, 420, 640, 480)),
    ]
    screen_search = _ScriptedFeedScreen([yt_initial], ocr_frames=[ocr_search])
    res_search = enrich_feed_niche(
        "youtube",
        screen_search,
        yt_initial,
        brand="vtubers",
        creator="@plaincreator",
        caption="Fun video",
        sleep=lambda _s: None,
    )
    assert screen_search.ocr_calls == 1
    assert res_search.source == "none"
    assert res_search.reason == ""
    assert res_search.ocr_used is False


# ---------------------------------------------------------------------------
# 7. AdbPhone.start_app cold secondary-user fallback
# ---------------------------------------------------------------------------


class _ColdUserStubPhone(AdbPhone):
    def __init__(self, *, dumpsys_output: str, user0_resolve: str) -> None:
        super().__init__("adb", "stub:5555", guard=fake_guard())
        self.commands: list[str] = []
        self._dumpsys = dumpsys_output
        self._user0_resolve = user0_resolve

    def shell(self, command: str, timeout: int = 60) -> str:
        self.guard.check("stub shell")
        self.commands.append(command)
        if "resolve-activity" in command and "--user 11" in command:
            return "No activity found"
        if "resolve-activity" in command and "--user 0" in command:
            return self._user0_resolve
        if command.startswith("dumpsys package "):
            return self._dumpsys
        if command.startswith("am start"):
            return "Starting: Intent { cmp=com.instagram.android/.activity.MainTabActivity }"
        return ""


def test_start_app_cold_user11_falls_back_to_user0_resolve_when_installed_true(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = [0.0]

    def _fake_monotonic() -> float:
        return clock[0]

    def _fake_sleep(secs: float) -> None:
        clock[0] += max(secs, 5.0)

    monkeypatch.setattr(adb_mod.time, "monotonic", _fake_monotonic)
    monkeypatch.setattr(adb_mod.time, "sleep", _fake_sleep)

    dumpsys = (
        "  User 0: ceDataInode=123 installed=true hidden=false\n"
        "  User 11: ceDataInode=456 installed=true hidden=false\n"
    )
    phone = _ColdUserStubPhone(
        dumpsys_output=dumpsys,
        user0_resolve="priority=0 preferredOrder=0\ncom.instagram.android/.activity.MainTabActivity",
    )
    out = phone.start_app(IG_PKG, user=11)
    assert "Starting: Intent" in out
    assert any(cmd.startswith("dumpsys package com.instagram.android") for cmd in phone.commands)
    assert any("--user 0 com.instagram.android" in cmd for cmd in phone.commands)
    assert any(cmd == "am start --user 11 -n 'com.instagram.android/.activity.MainTabActivity'" for cmd in phone.commands)


def test_start_app_cold_user11_raises_when_installed_false_even_if_user0_true(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = [0.0]

    def _fake_monotonic() -> float:
        return clock[0]

    def _fake_sleep(secs: float) -> None:
        clock[0] += max(secs, 5.0)

    monkeypatch.setattr(adb_mod.time, "monotonic", _fake_monotonic)
    monkeypatch.setattr(adb_mod.time, "sleep", _fake_sleep)

    dumpsys = (
        "  User 0: ceDataInode=123 installed=true hidden=false\n"
        "  User 11: ceDataInode=0 installed=false hidden=true\n"
    )
    phone = _ColdUserStubPhone(
        dumpsys_output=dumpsys,
        user0_resolve="com.instagram.android/.activity.MainTabActivity",
    )
    with pytest.raises(RuntimeError, match="not installed in user 11"):
        phone.start_app(IG_PKG, user=11)
    assert not any("--user 0" in cmd for cmd in phone.commands)
    assert not any(cmd.startswith("am start") for cmd in phone.commands)


# ---------------------------------------------------------------------------
# 8. Phase 2 hardening fixes (adversarial review regressions)
# ---------------------------------------------------------------------------


def _make_fatal_stop(kind: str) -> BaseException:
    if kind == "session_cutoff":
        return SessionCutoff("thermal_pause", "phone >= 45C")
    if kind == "needs_human":
        return NeedsHuman("captcha")
    if kind == "non_recoverable":
        return NonRecoverableStop("account_logged_out")
    if kind == "outside_window":
        return OutsideWindow("outside 06:00-10:00 WIB")
    if kind == "lock_held":
        return LockHeld("phone lock held")
    if kind == "adb_link_lost":
        return AdbLinkLostError(["adb", "shell", "uiautomator"], 1, "device offline", dead_s=125.0)
    raise AssertionError(f"unexpected kind: {kind}")


_FATAL_CASES = [
    ("session_cutoff", SessionCutoff),
    ("needs_human", NeedsHuman),
    ("non_recoverable", NonRecoverableStop),
    ("outside_window", OutsideWindow),
    ("lock_held", LockHeld),
    ("adb_link_lost", AdbLinkLostError),
]


@pytest.mark.parametrize(("exc_kind", "exc_cls"), _FATAL_CASES)
def test_enrich_fatal_stop_propagates_across_all_phases(exc_kind: str, exc_cls: type[BaseException]) -> None:
    # 1) Settle phase
    ig_settle_init = _ig_player_chrome("plaincreator") + [
        _ig_el("clips_caption_component", bounds=(48, 1900, 820, 2000)),
        Element(text="See more", bounds=(48, 1920, 260, 1980), clickable=True),
    ]

    class _RaiseOnSettle(_ScriptedFeedScreen):
        def elements(self, *, force_ocr: bool = False) -> list[Element]:
            raise _make_fatal_stop(exc_kind)

    with pytest.raises(exc_cls):
        enrich_feed_niche(
            "instagram",
            _RaiseOnSettle([ig_settle_init]),
            ig_settle_init,
            brand="vtubers",
            creator="plaincreator",
            caption="",
            sleep=lambda _s: None,
        )

    # 2) Caption expand phase
    tt_trunc = _tt_player_chrome("plaincreator") + [
        _tt_el("desc", text="Wait for the ending…more", bounds=(48, 1790, 780, 1850), clickable=True),
    ]

    class _RaiseOnExpand(_ScriptedFeedScreen):
        def tap_xy(self, x: int, y: int) -> None:
            raise _make_fatal_stop(exc_kind)

    with pytest.raises(exc_cls):
        enrich_feed_niche(
            "tiktok",
            _RaiseOnExpand([tt_trunc]),
            tt_trunc,
            brand="vtubers",
            creator="plaincreator",
            caption="Wait for the ending…more",
            sleep=lambda _s: None,
        )

    # 3) Collapse phase (standalone Hide, TT inline Hide, and IG scrim collapse)
    tt_expanded_hide = _tt_player_chrome("plaincreator") + [
        _tt_el("desc", text="Wait for the ending plain text", bounds=(48, 1400, 780, 1850)),
        Element(text="Hide", bounds=(48, 1860, 220, 1910), clickable=True),
    ]
    tt_expanded_inline = _tt_player_chrome("plaincreator") + [
        _tt_el("desc", text="Wait for the ending plain text Hide", bounds=(48, 1400, 780, 1850), clickable=True),
    ]
    ig_initial = _ig_player_chrome("plaincreator") + [
        _ig_el("clips_caption_component", bounds=(48, 1900, 820, 2000)),
        Element(text="Late night edit…", bounds=(48, 1910, 760, 1980), clickable=True),
    ]
    ig_expanded = _ig_player_chrome("plaincreator") + [
        _ig_el("clips_caption_component", bounds=(48, 1200, 820, 2000)),
        _ig_el("clips_caption_text", text="Late night edit plain text", bounds=(48, 1220, 820, 1980)),
    ]

    class _RaiseOnSecondTap(_ScriptedFeedScreen):
        def tap_xy(self, x: int, y: int) -> None:
            super().tap_xy(x, y)
            if len(self.tap_xys) == 2:
                raise _make_fatal_stop(exc_kind)

    with pytest.raises(exc_cls):
        enrich_feed_niche(
            "tiktok",
            _RaiseOnSecondTap([tt_expanded_hide]),
            tt_trunc,
            brand="vtubers",
            creator="plaincreator",
            caption="Wait for the ending…more",
            allow_ocr=False,
            sleep=lambda _s: None,
        )
    with pytest.raises(exc_cls):
        enrich_feed_niche(
            "tiktok",
            _RaiseOnSecondTap([tt_expanded_inline]),
            tt_trunc,
            brand="vtubers",
            creator="plaincreator",
            caption="Wait for the ending…more",
            allow_ocr=False,
            sleep=lambda _s: None,
        )
    with pytest.raises(exc_cls):
        enrich_feed_niche(
            "instagram",
            _RaiseOnSecondTap([ig_expanded]),
            ig_initial,
            brand="vtubers",
            creator="plaincreator",
            caption="Late night edit…",
            allow_ocr=False,
            sleep=lambda _s: None,
        )

    # 4) Recovery phase (both press_back and transient empty-dump retry read)
    left_player = [_tt_el("tf5", text="10 Following | 200 Followers", bounds=(48, 400, 720, 460))]

    class _RaiseOnRecoverBack(_ScriptedFeedScreen):
        def press_back(self) -> None:
            raise _make_fatal_stop(exc_kind)

    with pytest.raises(exc_cls):
        enrich_feed_niche(
            "tiktok",
            _RaiseOnRecoverBack([left_player]),
            tt_trunc,
            brand="vtubers",
            creator="plaincreator",
            caption="Wait for the ending…more",
            allow_ocr=False,
            sleep=lambda _s: None,
        )

    class _RaiseOnEmptyRetry(_ScriptedFeedScreen):
        def elements(self, *, force_ocr: bool = False) -> list[Element]:
            if self.elements_calls >= 1:
                raise _make_fatal_stop(exc_kind)
            return super().elements(force_ocr=force_ocr)

    with pytest.raises(exc_cls):
        enrich_feed_niche(
            "tiktok",
            _RaiseOnEmptyRetry([[]]),
            tt_trunc,
            brand="vtubers",
            creator="plaincreator",
            caption="Wait for the ending…more",
            allow_ocr=False,
            sleep=lambda _s: None,
        )

    # 5) Local OCR phase
    tt_sparse = _tt_player_chrome("plaincreator") + [
        _tt_el("desc", text="lol", bounds=(48, 1790, 220, 1850)),
    ]

    class _RaiseOnOcr(_ScriptedFeedScreen):
        def elements(self, *, force_ocr: bool = False) -> list[Element]:
            if force_ocr:
                raise _make_fatal_stop(exc_kind)
            return super().elements(force_ocr=force_ocr)

    with pytest.raises(exc_cls):
        enrich_feed_niche(
            "tiktok",
            _RaiseOnOcr([tt_sparse]),
            tt_sparse,
            brand="vtubers",
            creator="plaincreator",
            caption="lol",
            sleep=lambda _s: None,
        )


def test_caption_expand_tap_point_exact_coordinates_and_tt_truncated_regex() -> None:
    # 1. TT wrapped …more (bottom-right)
    tt_wrapped = _tt_el("desc", text="Wrapped caption reaching end…more", bounds=(48, 1750, 780, 1850), clickable=True)
    assert caption_expand_tap_point("tiktok", tt_wrapped) == (725, 1826)

    # 2. TT newline \n…more (bottom-left)
    tt_newline = _tt_el("desc", text="First line here\n…more", bounds=(48, 1750, 780, 1850), clickable=True)
    assert caption_expand_tap_point("tiktok", tt_newline) == (100, 1826)

    tt_newline_short_prefix = _tt_el("desc", text="Line 1\nxy…more", bounds=(48, 1750, 780, 1850), clickable=True)
    assert caption_expand_tap_point("tiktok", tt_newline_short_prefix) == (128, 1826)

    # 3. TT …more | See original (left of "| See original", avoiding See original right side)
    tt_see_orig = _tt_el("desc", text="Texto en español aquí…more | See original", bounds=(48, 1750, 820, 1850), clickable=True)
    assert caption_expand_tap_point("tiktok", tt_see_orig) == (434, 1826)
    tt_see_orig_wide = _tt_el("desc", text="Texto en español aquí…more | See original", bounds=(48, 1750, 920, 1850), clickable=True)
    assert caption_expand_tap_point("tiktok", tt_see_orig_wide) == (510, 1826)

    # 4. IG "See more" (left)
    ig_see_more = Element(text="See more", bounds=(48, 1920, 448, 1980), clickable=True)
    assert caption_expand_tap_point("instagram", ig_see_more) == (144, 1950)

    # 5. IG hashtag/mention caption (right end on …, avoiding #/@)
    ig_hashtag = Element(text="#gaming @friend check this…", bounds=(48, 1900, 828, 2020), clickable=True)
    assert caption_expand_tap_point("instagram", ig_hashtag) == (780, 1992)

    # 6. _TT_TRUNCATED_RE in both feed_enrich and niche_extract
    for regex in (feed_enrich._TT_TRUNCATED_RE, niche_extract._TT_TRUNCATED_RE):
        assert regex.search("Texto aquí…more | See original")
        assert regex.search("Texto aquí...more | See original")
        assert regex.search("Texto aquí…more\u2060 / Translating...")
        assert regex.search("Wait for it…more")
        assert not regex.search("Starbucks....")
        assert not regex.search("Translating...")
        assert not regex.search("Wait for more info")


def test_point_is_safe_to_tap_systemui_banner_vs_right_rail_edge() -> None:
    # 1. Unfiltered raw_elements containing com.android.systemui: banner blocks tap in both helper & enrich_feed_niche
    tt_desc = _tt_el("desc", text="Wait for the ending…more", bounds=(48, 1790, 780, 1850), clickable=True)
    sysui_banner = Element(
        resource_id="com.android.systemui:id/notification_panel",
        text="Download complete",
        bounds=(0, 1700, 1080, 1900),
        clickable=True,
    )
    raw_els = _tt_player_chrome("plaincreator") + [tt_desc, sysui_banner]
    tx, ty = caption_expand_tap_point("tiktok", tt_desc)
    screen = _ScriptedFeedScreen([raw_els])
    screen.current = raw_els
    assert point_is_safe_to_tap(screen, raw_els, tx, ty) is False

    res = enrich_feed_niche(
        "tiktok",
        screen,
        raw_els,
        brand="vtubers",
        creator="plaincreator",
        caption="Wait for the ending…more",
        allow_ocr=False,
        sleep=lambda _s: None,
    )
    assert screen.tap_xys == []
    assert screen.taps == []
    assert res.caption_expanded is False

    # 2. IG caption touching/bordering right-rail control at x=840 is NOT false-blocked
    ig_cap_840 = Element(text="#clip @friend check this…", bounds=(48, 1900, 840, 2000), clickable=True)
    ig_rail_840 = _ig_el("like_button", desc="Like", bounds=(840, 1880, 1060, 2020), clickable=True)
    ig_els = _ig_player_chrome("plaincreator") + [
        _ig_el("clips_caption_component", bounds=(48, 1890, 840, 2010)),
        ig_cap_840,
        ig_rail_840,
    ]
    ig_tx, ig_ty = caption_expand_tap_point("instagram", ig_cap_840)
    assert ig_tx == 792
    assert point_is_safe_to_tap(screen, ig_els, ig_tx, ig_ty) is True

    # 3. TT caption touching/slightly overlapping right-rail control at x=924 is NOT false-blocked at tap point
    tt_cap_924 = _tt_el("desc", text="Wait for the ending…more", bounds=(48, 1790, 924, 1850), clickable=True)
    tt_rail_924 = _tt_el("like_button", desc="Like video", bounds=(924, 1750, 1060, 1870), clickable=True)
    tt_els = _tt_player_chrome("plaincreator") + [tt_cap_924, tt_rail_924]
    tt_tx, tt_ty = caption_expand_tap_point("tiktok", tt_cap_924)
    assert tt_tx == 869
    assert point_is_safe_to_tap(screen, tt_els, tt_tx, tt_ty) is True

    # Even if caption box slightly crosses x=840 (e.g. x2=850) where element_is_safe_to_tap rejects, tap point at x=795 is safe
    ig_cap_850 = Element(text="#clip @friend check this…", bounds=(48, 1900, 850, 2000), clickable=True)
    ig_els_overlap = _ig_player_chrome("plaincreator") + [
        _ig_el("clips_caption_component", bounds=(48, 1890, 850, 2010)),
        ig_cap_850,
        ig_rail_840,
    ]
    assert element_is_safe_to_tap(screen, ig_els_overlap, ig_cap_850) is False
    ox, oy = caption_expand_tap_point("instagram", ig_cap_850)
    assert ox == 802
    assert point_is_safe_to_tap(screen, ig_els_overlap, ox, oy) is True


def test_collapse_tt_inline_hide_ig_30px_and_recover_transient_empty_dump() -> None:
    # 1. TT inline Hide collapse (height growth > 30px, no standalone Hide element)
    tt_initial = _tt_player_chrome("clipper_one") + [
        _tt_el("desc", text="Wait for it…more", bounds=(48, 1790, 780, 1850), clickable=True),
    ]
    tt_expanded_inline = _tt_player_chrome("clipper_one") + [
        _tt_el("desc", text="Wait for it Kobo Kanaeru #hololive", bounds=(48, 1400, 780, 1850), clickable=True),
    ]
    tt_screen = _ScriptedFeedScreen([tt_expanded_inline])
    tt_res = enrich_feed_niche(
        "tiktok",
        tt_screen,
        tt_initial,
        brand="vtubers",
        creator="clipper_one",
        caption="Wait for it…more",
        allow_ocr=False,
        sleep=lambda _s: None,
    )
    assert tt_res.source == "caption_expand"
    assert tt_screen.tap_xys == [(725, 1835), (725, 1826)]

    # Direct inline Hide text regex trigger even without > 30px height change
    tt_inline_text = _tt_player_chrome("clipper_one") + [
        _tt_el("desc", text="Short caption #hololive\nHide", bounds=(48, 1785, 780, 1855), clickable=True),
    ]
    direct_tt_screen = _ScriptedFeedScreen([tt_inline_text])
    _collapse_expanded_caption(
        "tiktok",
        direct_tt_screen,
        tt_initial,
        tt_inline_text,
        tt_inline_text,
        (1080, 2460),
        lambda _s: None,
    )
    assert direct_tt_screen.tap_xys == [(725, 1831)]

    # 2. IG -30px upward shift collapse even when expanded=False
    ig_before = _ig_player_chrome("plaincreator") + [
        _ig_el("clips_caption_component", bounds=(48, 1900, 820, 2000)),
    ]
    ig_after_moved = _ig_player_chrome("plaincreator") + [
        _ig_el("clips_caption_component", bounds=(48, 1860, 820, 2000)),
    ]
    ig_screen_moved = _ScriptedFeedScreen([ig_after_moved])
    _collapse_expanded_caption(
        "instagram",
        ig_screen_moved,
        ig_before,
        ig_after_moved,
        ig_after_moved,
        (1080, 2460),
        lambda _s: None,
        expanded=False,
    )
    assert ig_screen_moved.tap_xys == [(540, 590)]

    # Boundary: shift <= 30px and expanded=False does NOT tap
    ig_after_small = _ig_player_chrome("plaincreator") + [
        _ig_el("clips_caption_component", bounds=(48, 1870, 820, 2000)),
    ]
    ig_screen_small = _ScriptedFeedScreen([ig_after_small])
    _collapse_expanded_caption(
        "instagram",
        ig_screen_small,
        ig_before,
        ig_after_small,
        ig_after_small,
        (1080, 2460),
        lambda _s: None,
        expanded=False,
    )
    assert ig_screen_small.tap_xys == []

    # 3. _recover_if_left_player must NOT press Back on a transient empty dump []
    empty_retry_screen = _ScriptedFeedScreen([[]])
    recovered_empty = _recover_if_left_player("tiktok", empty_retry_screen, [], lambda _s: None)
    assert recovered_empty == []
    assert empty_retry_screen.back_calls == 0

    player_retry = _tt_player_chrome("plaincreator")
    player_retry_screen = _ScriptedFeedScreen([player_retry])
    recovered_player = _recover_if_left_player("tiktok", player_retry_screen, [], lambda _s: None)
    assert any(e.resource_id.endswith(":id/player_view") for e in recovered_player)
    assert player_retry_screen.back_calls == 0

    # When retry confirms non-player sheet, it DOES press Back once
    profile_sheet = [_tt_el("tf5", text="10 Following | 200 Followers", bounds=(48, 400, 720, 460))]
    sheet_screen = _ScriptedFeedScreen([profile_sheet, player_retry])
    recovered_from_sheet = _recover_if_left_player("tiktok", sheet_screen, [], lambda _s: None)
    assert sheet_screen.back_calls == 1
    assert any(e.resource_id.endswith(":id/player_view") for e in recovered_from_sheet)


@pytest.mark.parametrize(
    ("text", "brand"),
    [
        ("#HoloTaco", "vtubers"),
        ("#HoloFoil", "vtubers"),
        ("#HoloGraphic", "vtubers"),
        ("#HoloLens", "vtubers"),
        ("SpeedRunner", "speed"),
        ("SpeedRunner", "vtubers"),
        ("TimmyTurner", "timmy"),
        ("TimmyTurner", "vtubers"),
    ],
)
def test_camelcase_false_hit_prevention_stays_off_niche(text: str, brand: str) -> None:
    assert not creators.is_niche(text, brand, creator_handle=text), f"Unexpected CamelCase hit: {text!r} for {brand!r}"
    assert creators.niche_reason(text, brand, creator_handle=text) == ""


def test_ocr_confusable_roots_exclusions_and_yt_shorts_biboo_at_y1960() -> None:
    for excluded_root in ("suisei", "fubuki", "okayu", "korone"):
        assert excluded_root not in creators._OCR_CONFUSABLE_ROOTS
    for ambig in ("Su1se1", "Fubuk1", "0kayu", "K0r0ne"):
        assert creators.niche_reason("", "vtubers", ocr_text=ambig) == ""
        assert not creators.is_niche("", "vtubers", ocr_text=ambig)

    assert creators.niche_reason("", "vtubers", ocr_text="BIBo0") == "ocr:fuzzy:biboo"
    assert creators.niche_reason("", "vtubers", ocr_text="H0l0live") == "ocr:fuzzy:hololive"

    # YT Shorts title "BIBo0" at y = 1960 (~0.80 * 2460)
    yt_els = _yt_shorts_chrome("@plaincreator") + [
        Element(text="BIBo0", desc="BIBo0", resource_id="vision:ocr", bounds=(48, 1960, 320, 2020)),
    ]
    sig = extract_niche_signals("youtube", yt_els, creator="@plaincreator", caption="", screen_size=(1080, 2460))
    assert "BIBo0" in sig.ocr_text
    assert "BIBo0" not in sig.handles
    assert creators.niche_reason(sig.text, "vtubers", creator_handle=sig.primary_handle, ocr_text=sig.ocr_text) == "ocr:fuzzy:biboo"

    yt_initial = _yt_shorts_chrome("@plaincreator") + [
        Element(text="Clip title", bounds=(48, 1860, 420, 1920)),
    ]
    screen = _ScriptedFeedScreen([yt_initial], ocr_frames=[yt_els])
    res = enrich_feed_niche(
        "youtube",
        screen,
        yt_initial,
        brand="vtubers",
        creator="@plaincreator",
        caption="Clip title",
        sleep=lambda _s: None,
    )
    assert res.source == "local_ocr"
    assert res.ocr_used is True
    assert res.reason == "ocr:fuzzy:biboo"


def test_ocr_skeleton_ligature_and_one_edit_catches_yt_fx7_and_rejects_traps() -> None:
    # Real live RapidOCR misreads from yt_fx_7:
    # 1. @lsakiRiona (I -> l) + 踊#holoive (dropped l)
    assert creators.niche_reason("", "vtubers", ocr_text="@lsakiRiona") == "ocr:fuzzy:isakiriona"
    assert creators.niche_reason("", "vtubers", ocr_text="踊#holoive") == "ocr:fuzzy:hololive"
    # 2. @hdoliveEnglish (ol -> d ligature)
    assert creators.niche_reason("", "vtubers", ocr_text="@hdoliveEnglish").startswith("ocr:fuzzy:hololive")
    # 3. Non-OCR text does NOT trigger fuzzy OCR matching
    assert not creators.niche_reason("@lsakiRiona 踊#holoive @hdoliveEnglish", "vtubers")
    # 4. False-hit traps stay strictly off-niche even in OCR text
    for trap in (
        "tuber potato recipe",
        "holiday family vlog",
        "hollow knight boss",
        "hologram display",
        "holofoil pokemon card",
        "olive oil salad",
        "deliveries arriving soon",
    ):
        assert not creators.niche_reason("", "vtubers", ocr_text=trap), trap


def test_auto_compound_roots_does_not_generate_g2g_compounds() -> None:
    g2g_entry = creators._brand_entry("g2g")
    assert g2g_entry is not None
    roots = creators._auto_compound_roots(g2g_entry)
    assert roots == []
    assert "watchparty" not in roots
    assert "hottakes" not in roots
    assert not creators.is_niche("#NetflixWatchParty tonight!", "g2g")
    assert not creators.is_niche("#HotTakesOnly", "g2g")


def test_tt_ptm_unowned_blocked_and_symbol_only_display_fails_closed() -> None:
    assert _tt_sound_owned_by_creator("hololive English", "..", "hololive_en") is False
    assert _tt_sound_owned_by_creator("hololive English", "....", "hololive_en") is False
    assert _tt_sound_owned_by_creator("hololive English", "✨🔥", "hololive_en") is False

    # :id/ptm unowned "original sound - hololive_en - hololive" blocked when psc_owned=False
    els_ptm_blocked = [
        _tt_el("title", text="rachellereyes", bounds=(48, 1720, 420, 1775)),
        _tt_el("desc", text="Cute puppy day out", bounds=(48, 1790, 720, 1850)),
        _tt_el("psc", desc="original sound - otheruser by Other User", bounds=(48, 1920, 780, 1970)),
        _tt_el("ptm", text="original sound - hololive_en - hololive", bounds=(48, 1975, 780, 2020)),
    ]
    sig_ptm = extract_niche_signals("tiktok", els_ptm_blocked, creator="rachellereyes", caption="Cute puppy day out")
    assert sig_ptm.audio == ""
    assert "hololive_en" not in sig_ptm.handles
    assert not creators.is_niche(sig_ptm.text, "vtubers", creator_handle=sig_ptm.primary_handle)

    # Symbol-only display name (".." / "....") fails closed on psc and ptm
    for sym_name in ("..", "...."):
        els_sym = [
            _tt_el("title", text=sym_name, bounds=(48, 1720, 240, 1775)),
            _tt_el("desc", text="Weekend vlog", bounds=(48, 1790, 720, 1850)),
            _tt_el("psc", desc="original sound - hololive_en by hololive English", bounds=(48, 1920, 780, 1970)),
            _tt_el("ptm", text="original sound - hololive_en - hololive", bounds=(48, 1975, 780, 2020)),
        ]
        sig_sym = extract_niche_signals("tiktok", els_sym, creator=sym_name, caption="Weekend vlog")
        assert sig_sym.audio == ""
        assert "hololive_en" not in sig_sym.handles
        assert not creators.is_niche(sig_sym.text, "vtubers", creator_handle=sig_sym.primary_handle)


def test_ig_social_context_badges_filtered_from_topic_pills_and_extract_meta_fallback() -> None:
    badges = (
        "Liked by kobokanaeru",
        "Reposted by hololive_official",
        "Suggested for you",
        "Because you watched hololive",
    )

    # 1. Filtered from IG topic pills in extract_niche_signals
    pill_els = _ig_player_chrome("plaincreator") + [
        Element(text=badge, bounds=(120, 1660 + i * 25, 740, 1685 + i * 25))
        for i, badge in enumerate(badges)
    ] + [
        _ig_el("clips_caption_text", text="Evening kitchen prep", bounds=(48, 1920, 820, 1980)),
    ]
    sig = extract_niche_signals("instagram", pill_els, screen_size=(1080, 2460))
    assert sig.search_topic == ""
    assert not creators.is_niche(sig.text, "vtubers", creator_handle=sig.primary_handle)

    # 2. Filtered from InstagramWarmup._extract_meta fallback
    worker = object.__new__(InstagramWarmup)
    worker.screen = SimpleNamespace(size=lambda: (1080, 2460))
    fallback_els = [
        _ig_el("clips_author_username", text="plaincreator", bounds=(48, 1780, 440, 1840)),
        *[Element(text=badge, bounds=(48, 1620 + i * 40, 720, 1655 + i * 40)) for i, badge in enumerate(badges)],
        Element(text="Cooking pasta tonight", bounds=(48, 1950, 680, 2000)),
    ]
    creator, caption = worker._extract_meta(fallback_els)
    assert creator == "plaincreator"
    assert caption == "Cooking pasta tonight"


def test_start_app_rejects_hidden_system_packages_sh_error_and_broken_cache(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = [0.0]

    def _fake_monotonic() -> float:
        return clock[0]

    def _fake_sleep(secs: float) -> None:
        clock[0] += max(secs, 5.0)

    monkeypatch.setattr(adb_mod.time, "monotonic", _fake_monotonic)
    monkeypatch.setattr(adb_mod.time, "sleep", _fake_sleep)

    # 1. Hidden system packages says installed=true, but active Packages says installed=false / hidden=true
    for active_user11 in (
        "  User 11: ceDataInode=0 installed=false hidden=true\n",
        "  User 11: ceDataInode=123 installed=true hidden=true\n",
    ):
        dumpsys_hidden = (
            "Packages:\n"
            f"  Package [{IG_PKG}] (abc):\n"
            "    User 0: ceDataInode=123 installed=true hidden=false\n"
            + active_user11
            + "Hidden system packages:\n"
            f"  Package [{IG_PKG}] (def):\n"
            "    User 11: ceDataInode=456 installed=true hidden=false\n"
        )
        phone_hidden = _ColdUserStubPhone(
            dumpsys_output=dumpsys_hidden,
            user0_resolve=f"{IG_PKG}/.activity.MainTabActivity",
        )
        with pytest.raises(RuntimeError, match="not installed in user 11"):
            phone_hidden.start_app(IG_PKG, user=11)
        assert not any("--user 0" in cmd for cmd in phone_hidden.commands)
        assert not any(cmd.startswith("am start") for cmd in phone_hidden.commands)

    # 2. /system/bin/sh non-package output from resolve-activity must NEVER be accepted as a component
    class _ShRejectPhone(AdbPhone):
        def __init__(self) -> None:
            super().__init__("adb", "stub:5555", guard=fake_guard())
            self.commands: list[str] = []

        def shell(self, command: str, timeout: int = 60) -> str:
            self.guard.check("stub shell")
            self.commands.append(command)
            if "resolve-activity" in command:
                return "/system/bin/sh: cmd: inaccessible or not found"
            if command.startswith("dumpsys package "):
                return "  User 11: ceDataInode=0 installed=false hidden=true\n"
            return ""

    sh_phone = _ShRejectPhone()
    with pytest.raises(RuntimeError, match="not installed in user 11"):
        sh_phone.start_app(IG_PKG, user=11)
    assert not any("-n '/system/bin/sh" in cmd for cmd in sh_phone.commands)
    assert not any(cmd.startswith("am start") for cmd in sh_phone.commands)

    # 3. Cold user fallback: -n outputs "Error: ..." -> falls back to MAIN/LAUNCHER -p without caching broken component
    class _FallbackLauncherPhone(AdbPhone):
        def __init__(self) -> None:
            super().__init__("adb", "stub:5555", guard=fake_guard())
            self.commands: list[str] = []

        def shell(self, command: str, timeout: int = 60) -> str:
            self.guard.check("stub shell")
            self.commands.append(command)
            if "resolve-activity" in command and "--user 11" in command:
                return "No activity found"
            if "resolve-activity" in command and "--user 0" in command:
                return f"priority=0 preferredOrder=0\n{IG_PKG}/.BrokenActivity"
            if command.startswith("dumpsys package "):
                return (
                    "Packages:\n"
                    f"  Package [{IG_PKG}] (abc):\n"
                    "    User 0: ceDataInode=123 installed=true hidden=false\n"
                    "    User 11: ceDataInode=456 installed=true hidden=false\n"
                )
            if command.startswith("am start") and " -n " in command:
                return f"Error: Activity class {{{IG_PKG}/{IG_PKG}.BrokenActivity}} does not exist."
            if command.startswith("am start") and f"-p {IG_PKG}" in command:
                return f"Starting: Intent {{ act=android.intent.action.MAIN cat=[android.intent.category.LAUNCHER] pkg={IG_PKG} }}"
            return ""

    fb_phone = _FallbackLauncherPhone()
    out = fb_phone.start_app(IG_PKG, user=11)
    assert "Starting: Intent" in out
    assert (11, IG_PKG) not in fb_phone._component_cache
    assert any(
        cmd == f"am start --user 11 -a android.intent.action.MAIN -c android.intent.category.LAUNCHER -p {IG_PKG}"
        for cmd in fb_phone.commands
    )


def test_youtube_unicode_shorts_handle_and_top_right_watermark_guard() -> None:
    """Real yt_fx_8 screen-0114-ocr case: @寝落の達人 + Gigi Murin title + @sleeping_zs corner watermark."""
    from types import SimpleNamespace
    from robotapp.warmup.seed_steer import is_real_video_player

    els = [
        Element(resource_id="com.google.android.youtube:id/reel_watch_player", bounds=(0, 0, 1080, 2196)),
        Element(resource_id="com.google.android.youtube:id/reel_player_overlay_root", bounds=(0, 0, 1080, 2196)),
        Element(resource_id="com.google.android.youtube:id/reel_time_bar", bounds=(0, 2123, 1080, 2267)),
        Element(resource_id="vision:ocr", text="@sleeping_zs", desc="@sleeping_zs", bounds=(813, 220, 1079, 271)),
        Element(resource_id="vision:ocr", text="416", desc="416", bounds=(951, 1220, 1020, 1257)),
        Element(resource_id="vision:ocr", text="Share", desc="Share", bounds=(935, 1757, 1037, 1801)),
        Element(resource_id="vision:ocr", text="@寝落の達人", desc="@寝落の達人", bounds=(167, 1887, 456, 1943)),
        Element(
            resource_id="vision:ocr",
            text="You're Under Arrest 【Gigi Murin]",
            desc="You're Under Arrest 【Gigi Murin]",
            bounds=(49, 1993, 655, 2037),
        ),
        Element(resource_id="vision:ocr", text="【MMD", desc="【MMD", bounds=(683, 1993, 803, 2036)),
    ]
    stub = SimpleNamespace(screen=SimpleNamespace(size=lambda: (1080, 2460)))
    creator, caption = YouTubeWarmup._extract_shorts_meta(stub, els)
    assert creator == "@寝落の達人"
    assert "Gigi Murin" in caption
    assert is_real_video_player("youtube", els, long_form=False) is True

    sig = extract_niche_signals("youtube", els, creator=creator, caption=caption, screen_size=(1080, 2460))
    assert "@寝落の達人" in sig.handles
    assert creators.niche_reason(sig.text, "vtubers", creator_handle=sig.primary_handle, ocr_text=sig.ocr_text) == "kw:gigi murin"

    # Without bottom handle, top-right OCR watermark must NOT hijack fallback_creator
    watermark_only = [e for e in els if e.text != "@寝落の達人"]
    wm_creator, _ = YouTubeWarmup._extract_shorts_meta(stub, watermark_only)
    assert wm_creator == ""


def test_extract_meta_methods_work_on_simple_namespace_stubs() -> None:
    """All three platform extractors tolerate SimpleNamespace stubs used in unit tests."""
    from types import SimpleNamespace

    stub = SimpleNamespace(screen=SimpleNamespace(size=lambda: (1080, 2460)))
    tt_els = [
        _tt_el("title", text="creator_one", bounds=(40, 1720, 380, 1770)),
        _tt_el("tv_upvote", text="Reposted", bounds=(40, 1780, 320, 1830)),
        Element(resource_id="com.zhiliaoapp.musically:id/body", text="Actual caption text", bounds=(40, 1850, 700, 1910)),
    ]
    assert TikTokWarmup._extract_meta(stub, tt_els) == ("creator_one", "Actual caption text")

    ig_els = [
        Element(resource_id=f"{IG_PKG}:id/other", text="plainuser", bounds=(40, 1700, 320, 1750)),
        Element(resource_id=f"{IG_PKG}:id/other", text="Followed by hololive_en", bounds=(40, 1760, 500, 1800)),
        Element(resource_id=f"{IG_PKG}:id/other", text="Morning coffee routine", bounds=(40, 1810, 620, 1860)),
    ]
    assert InstagramWarmup._extract_meta(stub, ig_els) == ("plainuser", "Morning coffee routine")

    yt_els = [
        Element(resource_id="vision:ocr", text="@PlainChannel", desc="@PlainChannel", bounds=(160, 1890, 460, 1940)),
        Element(resource_id="vision:ocr", text="Subscribe", desc="Subscribe", bounds=(500, 1895, 680, 1935)),
        Element(resource_id="vision:ocr", text="Nice short title", desc="Nice short title", bounds=(50, 1995, 500, 2040)),
    ]
    assert YouTubeWarmup._extract_shorts_meta(stub, yt_els) == ("@PlainChannel", "Nice short title")


def test_tt_cqd_exact_tap_points_and_see_original_avoidance() -> None:
    """Real Infinix TikTok :id/cqd bounds keep taps dead-center on …more and away from See original."""
    desc_plain = _tt_el(
        "desc",
        text="the miniso at my mall is stupid and never has them #chiikawa #chiikawapl…\u2060more",
        bounds=(36, 1881, 840, 1989),
        clickable=True,
    )
    cqd_plain = _tt_el("cqd", text="", bounds=(724, 1935, 840, 1989), clickable=False)
    tx, ty = caption_expand_tap_point("tiktok", desc_plain, [desc_plain, cqd_plain])
    assert 724 <= tx <= 840
    assert 1935 <= ty <= 1989

    desc_orig = _tt_el(
        "desc",
        text="#ピングーdanced to “#ビビデバ” for us〜✨…\u2060more\u2060 \u2060|\u2060 \u2060See original",
        bounds=(36, 2073, 840, 2181),
        clickable=True,
    )
    cqd_orig = _tt_el("cqd", text="", bounds=(370, 2127, 840, 2181), clickable=False)
    tx2, ty2 = caption_expand_tap_point("tiktok", desc_orig, [desc_orig, cqd_orig])
    assert 370 <= tx2 <= 486, f"expected tap on …more left of See original, got {tx2}"
    assert 2127 <= ty2 <= 2181


def test_optional_write_guard_does_not_abort_probe_while_heat_still_propagates() -> None:
    """GuardedScreen write_guard on optional expand tap degrades cleanly, while heat cutoff propagates."""
    from robotapp.warmup.base import SessionCutoff

    desc = _tt_el("desc", text="Check out this clip …more", bounds=(36, 1881, 840, 1989), clickable=True)
    els = [
        _tt_el("player_view", desc="Video", bounds=(0, 0, 1080, 2400)),
        _tt_el("title", text="plainuser", bounds=(36, 1780, 420, 1840)),
        desc,
        _tt_el("cqd", bounds=(724, 1935, 840, 1989), clickable=False),
        Element(resource_id="com.zhiliaoapp.musically:id/like", desc="Like video. 12", bounds=(920, 1300, 1050, 1420)),
    ]

    class _GuardRefuseScreen:
        current = els

        def size(self) -> tuple[int, int]:
            return (1080, 2460)

        def elements(self, *, force_ocr: bool = False) -> list[Element]:
            return els

        def tap_xy(self, x: int, y: int) -> None:
            raise SessionCutoff("write_guard", "refused a coordinate without a visible target")

    res = enrich_feed_niche(
        "tiktok",
        _GuardRefuseScreen(),
        els,
        brand="vtubers",
        creator="plainuser",
        caption="Check out this clip …more",
        sleep=lambda _s: None,
        allow_tap_expand=True,
        allow_ocr=False,
    )
    assert res.reason == ""

    class _HeatCutoffScreen(_GuardRefuseScreen):
        def tap_xy(self, x: int, y: int) -> None:
            raise SessionCutoff("heat", "battery >= 45 C")

    with pytest.raises(SessionCutoff, match="45 C"):
        enrich_feed_niche(
            "tiktok",
            _HeatCutoffScreen(),
            els,
            brand="vtubers",
            creator="plainuser",
            caption="Check out this clip …more",
            sleep=lambda _s: None,
            allow_tap_expand=True,
            allow_ocr=False,
        )


def test_ig_multinode_caption_and_phase2_zero_hash_vtuber_additions() -> None:
    """Multi-node IG captions join cleanly, and new VTuber roots keep 0 false hits and frozen SHA256."""
    from robotapp.warmup.instagram import _reel_caption
    from robotapp.warmup import seedbench

    cap_els = [
        Element(resource_id=f"{IG_PKG}:id/clips_caption_component", bounds=(30, 1900, 860, 2140)),
        Element(text="Big collab announcement tonight!", bounds=(36, 1910, 800, 1980)),
        Element(text="#hololive #vtuber #clips", bounds=(36, 1990, 760, 2060)),
        Element(text="See less", bounds=(36, 2070, 220, 2120)),
    ]
    joined = _reel_caption(cap_els, "plainuser")
    assert "Big collab announcement tonight!" in joined
    assert "#hololive #vtuber #clips" in joined
    assert "See less" not in joined

    assert creators.niche_terms("vtubers") == set(seedbench.FROZEN_VTUBERS_TERMS)
    assert seedbench.FROZEN_VTUBERS_SHA256 == "7b2ecf93da5944e64751a3dc0131c414b74e672f92aa867ee75f58155fc6af87"
    assert "holo" not in creators.niche_terms("vtubers")
    for pos in ("hologra", "holoearth", "holotori", "holoflowglow", "samekosaba", "niminightmare", "dooby3d", "mintfantome", "shigureui"):
        assert creators.is_niche(pos, "vtubers", creator_handle=pos), pos
    for trap in (
        "#HoloGraphic nails",
        "hologram display",
        "marine aqua skincare routine",
        "Noel Chloe Christmas outfit",
        "Elizabeth and Amelia vlog",
        "hanging out with bae Gigi",
    ):
        assert not creators.is_niche(trap, "vtubers"), trap


def test_tt_tako_more_skip_expanded_cqd_hide_and_caption_puzzle_guard() -> None:
    """Live nd2_tt_1 fixes: skip Tako ' more', collapse expanded :id/cqd Hide below desc, keep real CAPTCHAs fatal."""
    from robotapp.fake import FakePhone
    from robotapp.recovery import detect_non_recoverable

    # 1. Real nd2_tt_1/screen-0018 Tako button (" more" without ellipsis or :id/cqd) -> do not tap
    tako_desc = _tt_el(
        "desc",
        text="hello kitty cafe #moodboard #nostalgia #aesthetic #2010s #hellokitty more",
        bounds=(36, 2058, 840, 2166),
        clickable=True,
    )
    assert find_caption_expand_target("tiktok", [tako_desc], (1080, 2460)) is None

    # 2. Real nd2_tt_1/screen-0029 expanded :id/cqd Hide sits right below expanded :id/desc.y2 (2112..2166)
    before_els = [
        _tt_el("desc", text="How to make a porkbelly ice cream\n…\u2060more", bounds=(36, 2058, 840, 2166), clickable=True),
        _tt_el("cqd", bounds=(724, 2112, 840, 2166), clickable=False),
    ]
    after_els = [
        _tt_el(
            "desc",
            text="How to make a porkbelly ice cream\n\n#porkbellycat #catsoftiktok #devonrex #fyp #猫 ",
            bounds=(36, 1876, 840, 2112),
            clickable=True,
        ),
        _tt_el("cqd", bounds=(747, 2112, 840, 2166), clickable=True),
    ]
    collapse_screen = _ScriptedFeedScreen([after_els])
    _collapse_expanded_caption(
        "tiktok", collapse_screen, before_els, after_els, after_els, (1080, 2460), lambda _s: None, expanded=True,
    )
    assert collapse_screen.tap_xys == [(793, 2139)]

    # 3. Video caption containing "puzzle" inside an active player must not false-stop as CAPTCHA, while real CAPTCHA still stops
    phone = FakePhone(guard=fake_guard())
    caption_only = [
        _tt_el("player_view", desc="Video", bounds=(0, 0, 1080, 2400)),
        _tt_el("desc", text="Hatsune Miku mystery puzzle collection", bounds=(36, 1900, 840, 2080)),
    ]
    assert detect_non_recoverable(phone, caption_only, "tiktok") is None
    real_captcha = [Element(text="Drag the slider to fit the puzzle", bounds=(40, 400, 900, 500))]
    hit = detect_non_recoverable(phone, real_captcha, "tiktok")
    assert hit is not None and hit[:2] == ("brand", "captcha")


def test_ig_expanded_caption_sheet_extracts_full_text_search_pill_and_closes_via_back() -> None:
    """Real nd2_ig_1/screen-0036 layout: XML caption + 'Search · ...' pill extracted, sheet closed via press_back."""
    before_els = [
        _ig_el("clips_video_container", desc="Reel by kitsuiakira. Double tap to play or pause.", bounds=(0, 108, 1080, 2196)),
        _ig_el("clips_author_username", text="kitsuiakira", desc="kitsuiakira", bounds=(156, 1947, 424, 2001)),
        _ig_el("inline_follow_button", text="Follow", desc="Follow Kiichan .... 狐井アキラ", bounds=(442, 1934, 645, 2020)),
        _ig_el("clips_caption_component", bounds=(48, 2037, 924, 2124)),
        Element(desc="i love u ♡ …", bounds=(48, 2053, 924, 2124), clickable=True),
    ]
    sheet_els = [
        _ig_el("clips_media_component", desc="Reel by kitsuiakira. Double tap to play or pause.", bounds=(0, 108, 1080, 2196)),
        _ig_el("clips_video_container", desc="Reel by kitsuiakira. Double tap to play or pause.", bounds=(218, 108, 862, 1171)),
        _ig_el("clips_author_username", text="kitsuiakira", desc="kitsuiakira", bounds=(171, 1147, 424, 1201)),
        _ig_el("inline_follow_button", text="Follow", desc="Follow Kiichan .... 狐井アキラ", bounds=(442, 1134, 645, 1220)),
        Element(text="kitsuiakira said i love u ♡\n\n(original by tubby nugget)", bounds=(75, 1274, 581, 1426), clickable=True),
        Element(text="Search · Kiichan original VTuber songs", desc="Search · Kiichan original VTuber songs", bounds=(120, 1617, 833, 1674)),
        _ig_el("layout_comment_thread_edittext_multiline", text="What do you think of this?", bounds=(168, 2220, 918, 2328), clickable=True),
    ]

    sig = extract_niche_signals("instagram", sheet_els, creator="kitsuiakira", caption="i love u ♡ …")
    assert "(original by tubby nugget)" in sig.caption
    assert sig.search_topic == "Kiichan original VTuber songs"
    assert sig.landscape is False
    assert sig.truncated is False
    assert creators.niche_reason(sig.text, "vtubers", creator_handle=sig.primary_handle) in ("kw:vtuber", "compound:vtuber")

    # Closing the sheet must press Back (not tap upper scrim) and stop once clips_caption_component returns
    screen = _ScriptedFeedScreen([before_els])
    _collapse_expanded_caption(
        "instagram", screen, before_els, sheet_els, sheet_els, (1080, 2460), lambda _s: None, expanded=True,
    )
    assert screen.back_calls == 1
    assert screen.tap_xys == []

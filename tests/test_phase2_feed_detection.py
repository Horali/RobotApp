"""Comprehensive Phase 2 tests for FEED niche detection, enrichment, and cold user launch."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from robotapp import adb as adb_mod
from robotapp.adb import AdbPhone
from robotapp.fake import fake_guard
from robotapp.ui import Element
from robotapp.warmup import creators
from robotapp.warmup.feed_enrich import (
    element_is_safe_to_tap,
    enrich_feed_niche,
    find_caption_expand_target,
    should_run_feed_ocr,
)
from robotapp.warmup.instagram import InstagramWarmup, reel_metadata
from robotapp.warmup.niche_extract import (
    NicheSignals,
    extract_niche_signals,
    merge_niche_signals,
)
from robotapp.warmup.plan import split_camel_text
from robotapp.warmup.tiktok import TikTokWarmup
from robotapp.warmup.youtube import YouTubeWarmup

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
    assert len(tt_screen.taps) == 2  # expand tap + Hide collapse tap
    assert tt_screen.taps[0].resource_id.endswith(":id/desc")
    assert tt_screen.taps[1].text == "Hide"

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
    assert len(ig_screen.taps) == 1
    assert ig_screen.tap_xys == [(540, 590)]  # modal scrim collapsed via upper video area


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
    assert len(screen.taps) == 1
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

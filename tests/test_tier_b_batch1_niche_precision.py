"""RED->GREEN Tier B Batch 1 regression tests: H-N1/H1, H2, H-N10, H11."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from robotapp.fake import FakePhone, fake_warmup_guard
from robotapp.ui import Element
from robotapp.warmup import creators
from robotapp.warmup.base import WarmupSessionDriver, WarmupSpec
from robotapp.warmup.instagram import InstagramWarmup
from robotapp.warmup.niche_extract import _tt_sound_owned_by_creator, extract_niche_signals
from robotapp.warmup.tiktok import TikTokWarmup
from robotapp.warmup.youtube import YouTubeWarmup


# ---------------------------------------------------------------------------
# H-N1 / H1: creators.py precision (OCR Levenshtein, d->ol/lo, holo/vallure, cooccur)
# ---------------------------------------------------------------------------
def test_hn1_ocr_fuzzy_rejects_substitutions_and_hd_olive_oil_while_keeping_real_drops() -> None:
    # Real live RapidOCR drops & ligatures must still match.
    assert creators.niche_reason("", "vtubers", ocr_text="@lsakiRiona") == "ocr:fuzzy:isakiriona"
    assert creators.niche_reason("", "vtubers", ocr_text="踊#holoive") == "ocr:fuzzy:hololive"
    assert creators.niche_reason("", "vtubers", ocr_text="@hdoliveEnglish").startswith("ocr:fuzzy:hololive")

    # False-positive 1-edit substitutions and substring d->ol/lo must be rejected.
    for fp in (
        "sololive concert tonight",
        "halolive gaming stream",
        "ironhouse gym tour",
        "ytuber_clips daily",
        "holocute nail art",
        "hd_olive_oil cooking recipe",
    ):
        assert creators.niche_reason("", "vtubers", ocr_text=fp) == "", f"unexpected OCR hit on {fp!r}"


def test_hn1_rejects_broad_holo_vallure_and_loose_cooccur_traps() -> None:
    for trap in (
        "New holo pokemon card pull!",
        "holographic holo nail polish tutorial",
        "vallure fashion lookbook 2026",
        "My skate ollie and zeta fraternity trip",
        "Flora and fauna vlog with gigi",
        "ina and fauna documentary",
        "mio and nene family vlog",
    ):
        assert not creators.is_niche(trap, "vtubers"), f"unexpected niche hit on {trap!r}"

    # Real VTuber keywords and unambiguous co-occurrence still match.
    assert creators.is_niche("Hololive EN collab with Pekora and Suisei!", "vtubers")
    assert creators.is_niche("Koseki Bijou funny moment", "vtubers")
    assert creators.is_niche("Calli and Gura karaoke duet", "vtubers")


# ---------------------------------------------------------------------------
# H2: niche_extract.py (IG Followed-by audio, TT sound owner, YT OCR isolation)
# ---------------------------------------------------------------------------
def test_h2_ig_audio_rejects_followed_by_and_social_noise() -> None:
    for noise in (
        "Followed by kobokanaeru",
        "Liked by hololive_en",
        "Reposted by kureijiollie",
        "Saved by biboo",
    ):
        els = [
            Element(resource_id="com.instagram.android:id/clips_viewer_container", desc="Reel by chef_bob. Double tap to play or pause.", bounds=(0, 0, 1080, 2150)),
            Element(resource_id="com.instagram.android:id/clips_author_username", text="chef_bob", bounds=(48, 1780, 420, 1840)),
            Element(resource_id="", desc=noise, bounds=(160, 1855, 700, 1900)),
            Element(resource_id="com.instagram.android:id/clips_caption_text", text="Garlic pasta", bounds=(48, 1920, 760, 1980)),
        ]
        sig = extract_niche_signals("instagram", els, screen_size=(1080, 2460))
        assert sig.audio == "", f"IG audio leaked {noise!r}: {sig.audio!r}"
        assert not creators.is_niche(sig.text, "vtubers", creator_handle=sig.primary_handle)


def test_h2_tt_sound_owner_fails_closed_on_blank_title_short_prefix_and_unowned_original_sound() -> None:
    assert _tt_sound_owned_by_creator("hololive English", "", "hololive_en") is False
    assert _tt_sound_owned_by_creator("hololive English", "   ", "hololive_en") is False
    assert _tt_sound_owned_by_creator("hololive", "hol", "hololive_official") is False
    assert _tt_sound_owned_by_creator("kiorafishing", "kio", "kiorafishing") is False
    assert _tt_sound_owned_by_creator("HololiveFan", "HololiveFan Clips", "randomvtubersclip") is True

    # Blank title + unowned original sound without " by " must not leak into handles or audio.
    els = [
        Element(resource_id="com.zhiliaoapp.musically:id/desc", text="Cute cat nap", bounds=(48, 1790, 720, 1850)),
        Element(resource_id="com.zhiliaoapp.musically:id/psc", desc="Sound: original sound - hololive_en", bounds=(48, 1920, 780, 1970)),
        Element(resource_id="com.zhiliaoapp.musically:id/ptm", text="Contains: original sound - hololive_en", bounds=(48, 1975, 780, 2020)),
    ]
    sig = extract_niche_signals("tiktok", els, creator="", caption="Cute cat nap")
    assert sig.audio == ""
    assert "hololive_en" not in sig.handles
    assert not creators.is_niche(sig.text, "vtubers", creator_handle=sig.primary_handle)


def test_h2_yt_extract_signals_never_leaks_vision_ocr_into_handles_or_extra() -> None:
    els = [
        Element(text="@hololive_fake_watermark", desc="@hololive_fake_watermark", resource_id="vision:ocr", bounds=(48, 1780, 620, 1835)),
        Element(text="Hololive secret banner", desc="Hololive secret banner", resource_id="vision:ocr", bounds=(48, 1960, 640, 2020)),
        Element(text="Cooking pasta tonight", resource_id="", bounds=(48, 1860, 620, 1915)),
    ]
    sig = extract_niche_signals("youtube", els, creator="@chef_bob", caption="Cooking pasta tonight", screen_size=(1080, 2460))
    assert sig.handles == ("@chef_bob",)
    assert "@hololive_fake_watermark" not in sig.handles
    assert "Hololive secret banner" not in sig.extra
    assert "Hololive secret banner" in sig.ocr_text


# ---------------------------------------------------------------------------
# H-N10: YouTube Shorts _extract_shorts_meta rejects 1-char @9 and CTA watermarks in primary band
# ---------------------------------------------------------------------------
def test_hn10_yt_shorts_meta_rejects_one_char_handle_and_bottom_cta_watermark() -> None:
    worker = object.__new__(YouTubeWarmup)
    worker.screen = SimpleNamespace(size=lambda: (1080, 2460))

    els_short = [
        Element(text="@9", bounds=(48, 1780, 180, 1835)),
        Element(text="Subscribe to @hololive_official", bounds=(48, 1840, 720, 1895)),
        Element(text="@real_channel_name", bounds=(48, 1900, 520, 1955)),
        Element(text="Funny clip title", bounds=(48, 1960, 620, 2015)),
    ]
    creator, caption = worker._extract_shorts_meta(els_short)
    assert creator == "@real_channel_name"
    assert caption == "Funny clip title"

    els_only_bad = [
        Element(text="@9", bounds=(48, 1780, 180, 1835)),
        Element(text="Follow @hololive_official", bounds=(48, 1840, 720, 1895)),
    ]
    creator2, _ = worker._extract_shorts_meta(els_only_bad)
    assert creator2 == ""


# ---------------------------------------------------------------------------
# H11: Post-watch drift (same_creator=False) must NOT copy old caption onto new creator (TT, IG, YT)
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("platform", ["tiktok", "instagram", "youtube"])
def test_h11_drifted_creator_with_empty_caption_never_inherits_previous_caption(platform: str, monkeypatch) -> None:
    spec = WarmupSpec.from_json(
        {
            "proto": 1,
            "job_id": f"h11-{platform}",
            "brand": "vtubers Clips",
            "brand_id": "a3fbbea9b9fb493bb1473577aa94ad95",
            "user": 11,
            "profile_id": f"p-{platform}",
            "platform": platform,
            "account_handle": "vtubersclips70",
            "day_index": 2,
            "targets": {"watch_time_s": 5, "likes": 0, "saves": 0, "follows": 0, "subscribes": 0, "comments": 0},
            "niche_keywords": ["hololive", "vtuber"],
            "off_niche_ratio": 0.0,
            "test_mode": True,
        }
    )

    if platform == "tiktok":
        frames = [
            [
                Element(text="For You", bounds=(400, 80, 680, 140)),
                Element(resource_id="com.zhiliaoapp.musically:id/title", text="@hololive_en", bounds=(48, 1720, 420, 1775)),
                Element(resource_id="com.zhiliaoapp.musically:id/desc", text="Hololive Biboo clutch clip", bounds=(48, 1790, 780, 1860)),
            ],
            [
                Element(text="For You", bounds=(400, 80, 680, 140)),
                Element(resource_id="com.zhiliaoapp.musically:id/title", text="@chef_bob", bounds=(48, 1720, 420, 1775)),
            ],
        ]
    elif platform == "instagram":
        frames = [
            [
                Element(desc="Reels", bounds=(400, 2240, 680, 2360), selected=True),
                Element(resource_id="com.instagram.android:id/clips_viewer_container", desc="Reel by hololive_en. Double tap to play or pause.", bounds=(0, 0, 1080, 2150)),
                Element(resource_id="com.instagram.android:id/clips_author_username", text="hololive_en", bounds=(48, 1780, 420, 1840)),
                Element(resource_id="com.instagram.android:id/clips_caption_text", text="Hololive Biboo clutch clip", bounds=(48, 1920, 780, 1980)),
            ],
            [
                Element(desc="Reels", bounds=(400, 2240, 680, 2360), selected=True),
                Element(resource_id="com.instagram.android:id/clips_viewer_container", desc="Reel by chef_bob. Double tap to play or pause.", bounds=(0, 0, 1080, 2150)),
                Element(resource_id="com.instagram.android:id/clips_author_username", text="chef_bob", bounds=(48, 1780, 420, 1840)),
            ],
        ]
    else:
        frames = [
            [
                Element(desc="Shorts", bounds=(270, 2240, 540, 2360), selected=True),
                Element(text="@hololive_en", bounds=(48, 1780, 420, 1835)),
                Element(text="Hololive Biboo clutch clip", bounds=(48, 1860, 780, 1920)),
                Element(desc="like this video", bounds=(920, 1400, 1060, 1520)),
            ],
            [
                Element(desc="Shorts", bounds=(270, 2240, 540, 2360), selected=True),
                Element(text="@chef_bob", bounds=(48, 1780, 420, 1835)),
                Element(desc="like this video", bounds=(920, 1400, 1060, 1520)),
            ],
        ]

    class _DriftScreen:
        def __init__(self) -> None:
            self.idx = 0

        def size(self) -> tuple[int, int]:
            return (1080, 2400)

        def elements(self, **_kw) -> list[Element]:
            return list(frames[min(self.idx, len(frames) - 1)])

        def swipe_curve(self, _plan) -> None:
            pass

        def press_back(self) -> None:
            pass

        def tap(self, _el) -> None:
            pass

    screen = _DriftScreen()
    events: list[dict] = []
    driver = WarmupSessionDriver(spec, FakePhone(guard=fake_warmup_guard()), screen, events.append, sleep=lambda _s: None)

    orig_watch = driver.watch_niche_item

    def _watch_and_drift(*args, **kwargs):
        res = orig_watch(*args, **kwargs)
        screen.idx = 1
        driver.watch_s = 10.0
        return res

    monkeypatch.setattr(driver, "watch_niche_item", _watch_and_drift)

    if platform == "tiktok":
        w = TikTokWarmup(driver)
        w._feed_loop()
    elif platform == "instagram":
        w = InstagramWarmup(driver)
        w._reels_loop()
    else:
        w = YouTubeWarmup(driver)
        monkeypatch.setattr(w, "_open_shorts_tab", lambda: True)
        monkeypatch.setattr(w, "_wait_shorts_ready", lambda els: els)
        w._shorts_loop(5.0)

    feed_evs = [e for e in events if e.get("t") == "feed_item"]
    assert len(feed_evs) == 1
    assert "chef_bob" in feed_evs[0]["creator"]
    assert feed_evs[0]["caption"] == "", f"drifted creator inherited previous caption: {feed_evs[0]}"

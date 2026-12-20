"""Comprehensive tests for zero-cost multi-app niche extraction, matching, and learned creators."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from robotapp.fake import FakePhone, FakeScreen
from robotapp.ui import Element
from robotapp.warmup import creators
from robotapp.warmup.base import WarmupSessionDriver
from robotapp.warmup.learned_creators import load_learned_handles, observe_matched_clip
from robotapp.warmup.niche_extract import extract_niche_signals, extract_niche_text
from robotapp.warmup.plan import GAMING_WORDS, normalize_niche_text
from robotapp.warmup.replay_screen import SimClock, build_vtubers_spec
from robotapp.warmup.youtube import YouTubeWarmup

IG_PKG = "com.instagram.android"
TT_PKG = "com.zhiliaoapp.musically"
YT_PKG = "com.google.android.youtube"


def _ig_el(rid: str, **kwargs) -> Element:
    return Element(resource_id=f"{IG_PKG}:id/{rid}", **kwargs)


def _tt_el(rid: str, **kwargs) -> Element:
    return Element(resource_id=f"{TT_PKG}:id/{rid}", **kwargs)


# ---------------------------------------------------------------------------
# 1. Multi-app signal extraction (IG / TT / YT)
# ---------------------------------------------------------------------------


def test_ig_extracts_follow_display_name_collabs_and_unlabeled_audio() -> None:
    els = [
        _ig_el("clips_viewer_container", desc="Reel by randomchef. Double tap to play or pause.", bounds=(0, 0, 1080, 2150)),
        _ig_el("clips_author_username", text="randomchef, robocosan_hololive", bounds=(48, 1780, 620, 1840)),
        _ig_el("inline_follow_button", desc="Follow ロボ子さん / Robocosan", bounds=(640, 1775, 860, 1845)),
        Element(resource_id="", desc="Shirakami Fubuki - Hololive Mix", bounds=(160, 1855, 760, 1900)),
        _ig_el("clips_caption_text", text="Late night studio jam", bounds=(48, 1920, 820, 1980)),
    ]
    sig = extract_niche_signals("instagram", els, screen_size=(1080, 2460))
    assert sig.handles == ("randomchef", "robocosan_hololive")
    assert sig.display_name == "ロボ子さん / Robocosan"
    assert sig.audio == "Shirakami Fubuki - Hololive Mix"
    assert sig.caption == "Late night studio jam"
    assert creators.is_niche(sig.text, "vtubers", creator_handle=sig.primary_handle)


def test_ig_skips_generic_audio_labels() -> None:
    for noise in ("Original audio", "Template from CapCut"):
        els = [
            _ig_el("clips_viewer_container", desc="Reel by plainchef. Double tap to play or pause.", bounds=(0, 0, 1080, 2150)),
            _ig_el("clips_author_username", text="plainchef", bounds=(48, 1780, 420, 1840)),
            Element(resource_id="", desc=noise, bounds=(160, 1855, 700, 1900)),
            _ig_el("clips_caption_text", text="Simple dinner prep", bounds=(48, 1920, 760, 1980)),
        ]
        sig = extract_niche_signals("instagram", els, screen_size=(1080, 2460))
        assert sig.audio == ""
        assert not creators.is_niche(sig.text, "vtubers", creator_handle=sig.primary_handle)


def test_tt_extracts_psc_ptm_vp6_be2_and_excludes_repost_banner() -> None:
    els = [
        _tt_el("title", text="HololiveFan Clips", bounds=(48, 1720, 420, 1775)),
        _tt_el("desc", text="Late night drawing session", bounds=(48, 1790, 780, 1860)),
        _tt_el("psc", desc="original sound - randomvtubersclip by HololiveFan", bounds=(48, 1920, 740, 1970)),
        _tt_el("ptm", text="SSS - Hololive Idol Project", bounds=(48, 1975, 760, 2020)),
        _tt_el("vp6", text="Search · hololive indonesia", bounds=(48, 2030, 620, 2080)),
        _tt_el("be2", text="#ホロライブ", bounds=(48, 2085, 360, 2130)),
    ]
    sig = extract_niche_signals("tiktok", els, creator="HololiveFan Clips", caption="Late night drawing session")
    assert "randomvtubersclip" in sig.handles
    assert sig.display_name == "HololiveFan Clips"
    assert "HololiveFan" in sig.audio
    assert "SSS - Hololive Idol Project" in sig.audio
    assert sig.search_topic == "hololive indonesia"
    assert "#ホロライブ" in sig.extra
    assert creators.is_niche(sig.text, "vtubers", creator_handle=sig.primary_handle)


def test_tt_excludes_tv_upvote_repost_trap_on_non_niche_clip() -> None:
    for reposter in ("Doron's World reposted", "hololive_lover reposted"):
        els = [
            _tt_el("tv_upvote", text=reposter, bounds=(48, 1660, 600, 1705)),
            _tt_el("title", text="Roblox Gamer", bounds=(48, 1720, 420, 1775)),
            _tt_el("desc", text="JJK Gojo vs Sukuna Roblox obby #roblox #jjk", bounds=(48, 1790, 820, 1860)),
            _tt_el("ptm", text="original sound", bounds=(48, 1975, 420, 2020)),
        ]
        niche_text = extract_niche_text("tiktok", els, creator="Roblox Gamer", caption="JJK Gojo vs Sukuna Roblox obby #roblox #jjk")
        assert "reposted" not in niche_text.casefold()
        assert "hololive_lover" not in niche_text.casefold()
        assert not creators.is_niche(niche_text, "vtubers", creator_handle="Roblox Gamer")


def test_tt_mixed_case_handle_creator_populates_handles_without_psc() -> None:
    els = [
        _tt_el("title", text="KosekiBijou", bounds=(48, 1720, 420, 1775)),
        _tt_el("desc", text="Morning rock smash!", bounds=(48, 1790, 780, 1860)),
    ]
    sig = extract_niche_signals("tiktok", els, creator="KosekiBijou", caption="Morning rock smash!")
    assert sig.primary_handle == "KosekiBijou"
    assert creators.is_niche(sig.text, "vtubers", creator_handle=sig.primary_handle)


def test_yt_shorts_prefers_lower_handle_over_in_video_watermark_and_reads_pills() -> None:
    worker = object.__new__(YouTubeWarmup)
    worker.screen = SimpleNamespace(size=lambda: (1080, 2460))
    els = [
        Element(text="@itsredeofficial", desc="@itsredeofficial", resource_id="vision:ocr", bounds=(120, 380, 460, 440)),
        Element(text="@kyrosmellz", desc="@kyrosmellz", resource_id="vision:ocr", bounds=(48, 1780, 400, 1835)),
        Element(text="Fun stream clip tonight", desc="Fun stream clip tonight", resource_id="vision:ocr", bounds=(48, 1860, 760, 1920)),
        Element(text='Search "hololive english"', desc='Search "hololive english"', resource_id="", bounds=(48, 1980, 560, 2035)),
        Element(text="Koseki Bijou karaoke night", desc="Koseki Bijou karaoke night", resource_id="vision:ocr", bounds=(48, 2120, 720, 2175)),
    ]
    creator, caption = worker._extract_shorts_meta(els)
    assert creator == "@kyrosmellz"
    assert caption == "Fun stream clip tonight"

    sig = extract_niche_signals("youtube", els, creator=creator, caption=caption, screen_size=(1080, 2460))
    assert sig.search_topic == "hololive english"
    assert "Koseki Bijou karaoke night" in sig.ocr_text
    assert "Koseki Bijou karaoke night" not in sig.extra
    assert creators.is_niche(sig.text, "vtubers", creator_handle=creator, ocr_text=sig.ocr_text)


def test_yt_shorts_reads_go_to_channel_japanese_display_name() -> None:
    els = [
        Element(desc="Go to channel 兎田ぺこら", bounds=(48, 1760, 620, 1830)),
        Element(text="@usadapekora_clipper", bounds=(48, 1780, 500, 1835)),
        Element(text="Funny scream compilation", bounds=(48, 1860, 760, 1920)),
    ]
    sig = extract_niche_signals("youtube", els, creator="@usadapekora_clipper", caption="Funny scream compilation")
    assert sig.display_name == "兎田ぺこら"
    assert creators.is_niche(sig.text, "vtubers", creator_handle=sig.primary_handle)


# ---------------------------------------------------------------------------
# 2. Keyword, NFKC, compound/fan pattern, and co-occurrence matching
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "sample",
    [
        "白上フブキ 配信切り抜き",
        "兎田ぺこらぺこーら",
        "さくらみこ おもしろ",
        "星街すいせい 歌枠",
        "音乃瀬奏 ピアノ",
        "音乃濑奏 歌ってみた",
        "儒烏風亭らでん 美術館",
        "ｈｏｌｏｌｉｖｅ EN clip",
        "𝐕𝐓𝐮𝐛𝐞𝐫 singing stream",
        "ho\u200blo\u200blive highlight",
        "randomvtubersclip new edit",
        "hololiveproduction_en clip",
        "hololiveid_official moment",
        "@hololiveEnglish premiere",
        "@HoloShortClips daily",
        "momenzuvt best clip",
        "pebblesonaa short",
        "simpostingch edit",
        "holoclips99 highlights",
        "lizrose_holoen karaoke",
        "nijiclips24 best moment",
        "kobo and ollie hilarious collab",
        "pekora meets miko in minecraft",
        "gura laughing with calli",
    ],
)
def test_niche_positives(sample: str) -> None:
    assert normalize_niche_text("ho\u200blo\u200blive") == "hololive"
    assert creators.is_niche(sample, "vtubers"), f"Expected niche match for: {sample!r}"
    assert creators.niche_reason(sample, "vtubers")


@pytest.mark.parametrize(
    "handle",
    [
        "hololiveproduction_en",
        "hololiveid_official",
        "@hololiveEnglish",
        "kobokanaeru",
        "kureijiollie",
        "moonahoshinova",
        "KosekiBijou",
    ],
)
def test_official_option_a_handles_match_without_caption_keywords(handle: str) -> None:
    assert creators.is_niche(f"{handle} Morning coffee stream", "vtubers", creator_handle=handle)


@pytest.mark.parametrize(
    "sample",
    [
        "3D hologram concert projection",
        "holographic pokemon card unboxing",
        "holoenzyme biochemistry lecture",
        "holoprosencephaly medical review",
        "alcohol free mojito recipe",
        "vermontvt autumn foliage drive",
        "kobo ereader Clara BW review",
        "zeta phi beta sorority step show",
        "okayu rice porridge breakfast",
        "japanese choco korone bakery bread",
        "ひろゆき 切り抜き 論破",
        "hellobeacon travel vlog",
        "taotan cos photoshoot",
        "Doron's World reposted Roblox obby",
        "JJK Gojo edit #anime",
        "fortnite victory royale clutch",
        "minecraft survival ep 10",
        "valorant radiant montage",
        "",
        "   ",
    ],
)
def test_strict_false_hit_negatives(sample: str) -> None:
    assert not creators.is_niche(sample, "vtubers"), f"Unexpected false hit for: {sample!r}"
    assert creators.niche_reason(sample, "vtubers") == ""


@pytest.mark.parametrize("word", list(GAMING_WORDS))
def test_generic_gaming_words_alone_do_not_match_vtubers(word: str) -> None:
    assert not creators.is_niche(f"Best {word} highlights today", "vtubers")


# ---------------------------------------------------------------------------
# 3. Learned creators auto-promotion & self-match guard
# ---------------------------------------------------------------------------


def test_learned_creators_promotion_lifecycle(tmp_path) -> None:
    store = tmp_path / "learned_creators.json"
    brand = "a3fbbea9b9fb493bb1473577aa94ad95"

    # 1 and 2 distinct clips must NOT promote.
    assert observe_matched_clip(brand, "tiktok", "@clipper_alpha", "clip_1", caption="Hololive 1", path=store) is False
    assert observe_matched_clip(brand, "tiktok", "@clipper_alpha", "clip_2", caption="Hololive 2", path=store) is False
    assert load_learned_handles(brand, platform="tiktok", path=store) == set()

    # Duplicate clip_id must NOT double-count toward promotion.
    assert observe_matched_clip(brand, "tiktok", "@clipper_alpha", "clip_2", caption="Hololive 2 dup", path=store) is False
    assert load_learned_handles(brand, platform="tiktok", path=store) == set()

    # 3rd distinct clip promotes and persists across reload.
    assert observe_matched_clip(brand, "tiktok", "@clipper_alpha", "clip_3", caption="Hololive 3", path=store) is True
    loaded = load_learned_handles(brand, platform="tiktok", path=store)
    assert loaded == {"clipper_alpha"}
    assert creators.niche_reason(
        "Unlabeled funny clip", brand, creator_handle="clipper_alpha", learned_handles=loaded,
    ) == "learned:clipper_alpha"

    # Rejecting blocks both loading and future re-promotion.
    raw = json.loads(store.read_text(encoding="utf-8"))
    raw["brands"]["a3fbbea9"]["rejected"].append("clipper_alpha")
    store.write_text(json.dumps(raw), encoding="utf-8")
    assert load_learned_handles(brand, platform="tiktok", path=store) == set()
    assert observe_matched_clip(brand, "tiktok", "@clipper_alpha", "clip_4", caption="Hololive 4", path=store) is False

    # Own handles and off-limits brands never promote.
    assert (
        observe_matched_clip(
            brand,
            "instagram",
            "@my_own_acct",
            "clip_9",
            own_handles=frozenset({"my_own_acct"}),
            min_clips=1,
            path=store,
        )
        is False
    )
    assert observe_matched_clip("gta6", "tiktok", "@rockstar_fan", "clip_10", min_clips=1, path=store) is False
    assert observe_matched_clip("a71775cde9e44208b00c71b2be00fdce", "tiktok", "@rockstar_fan", "clip_11", min_clips=1, path=store) is False
    assert load_learned_handles("gta6", path=store) == set()
    assert load_learned_handles("a71775cde9e44208b00c71b2be00fdce", path=store) == set()


def test_driver_observe_niche_clip_self_match_guard(tmp_path) -> None:
    store = tmp_path / "learned_creators.json"
    brand = "vtubers"
    # Pre-seed @prelearned as an approved learned creator (no static match on plain captions).
    for idx in range(3):
        observe_matched_clip(brand, "instagram", "@prelearned", f"seed_{idx}", path=store)
    assert load_learned_handles(brand, platform="instagram", path=store) == {"prelearned"}

    spec = build_vtubers_spec("instagram", queries=["hololive"])
    spec.brand_id = "vtubers"
    driver = WarmupSessionDriver(
        spec,
        FakePhone(),
        FakeScreen(),
        lambda _ev: None,
        clock=SimClock().now,
        learned_creators_path=store,
    )
    assert driver.is_niche_text("Just coffee", creator="prelearned") is True

    # Self-match guard: a clip matching ONLY via learned_handles must not self-reinforce.
    assert (
        driver.observe_niche_clip(
            creator="prelearned",
            caption="Just coffee",
            niche_text="prelearned Just coffee",
            clip_id="reused_1",
        )
        is False
    )
    raw = json.loads(store.read_text(encoding="utf-8"))
    assert len(raw["brands"]["vtubers"]["candidates"]["instagram:prelearned"]["clip_ids"]) == 3

    # Static matches DO increment and promote a new clipper after 3 distinct clips.
    for idx in range(3):
        promoted = driver.observe_niche_clip(
            creator="freshclipper",
            caption=f"Hololive clip {idx}",
            niche_text=f"freshclipper Hololive clip {idx} #hololive",
            clip_id=f"c_{idx}",
        )
        assert promoted is (idx == 2)
    assert "freshclipper" in load_learned_handles(brand, platform="instagram", path=store)


# ---------------------------------------------------------------------------
# 4. Non-vtubers brand isolation
# ---------------------------------------------------------------------------


def test_non_vtubers_brand_isolation() -> None:
    for other in ("speed", "timmy", "g2g"):
        assert not creators.is_niche("hololive vtuber 白上フブキ #hololive", other)
    assert not creators.is_niche("gta6 rockstar trailer #gta6", "gta6")
    assert not creators.is_niche("gta6 rockstar trailer #gta6", "a71775cde9e44208b00c71b2be00fdce")
    assert creators.is_niche("pottery wheel glazing tutorial", "custom_brand", extra_keywords=["pottery"])
    assert not creators.is_niche("hololive vtuber clip", "custom_brand", extra_keywords=["pottery"])


def test_default_learned_store_ignores_non_adb_mock_phones(monkeypatch, tmp_path) -> None:
    fake_default = tmp_path / "should_not_exist.json"
    monkeypatch.setattr("robotapp.warmup.base.DEFAULT_LEARNED_CREATORS_PATH", fake_default)
    spec = build_vtubers_spec("tiktok", queries=["hololive"])
    mock_phone = SimpleNamespace(serial="mock:0", guard=None)
    driver = WarmupSessionDriver(spec, mock_phone, FakeScreen(), lambda _ev: None, clock=SimClock().now)
    assert driver._learned_creators_path is None
    assert (
        driver.observe_niche_clip(
            creator="hololive_clipper",
            caption="Hololive clip #hololive",
            niche_text="hololive_clipper Hololive clip #hololive",
            clip_id="mock_1",
        )
        is False
    )
    assert not fake_default.exists()

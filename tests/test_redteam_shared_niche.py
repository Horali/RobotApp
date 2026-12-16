"""Adversarial red-team tests for RobotApp shared niche & warmup guards (RT-070, RT-073, RT-078, RT-079, RT-080)."""

from __future__ import annotations

import concurrent.futures
import json
import os
from pathlib import Path

import pytest

from robotapp.errors import RobotError
from robotapp.ui import Element
from robotapp.warmup import creators, niche_core
from robotapp.warmup.base import WarmupSpec
from robotapp.warmup.niche_extract import _tt_sound_owned_by_creator, extract_niche_signals
from robotapp.warmup.plan import evaluate_fyp_niche_ratio

IG_PKG = "com.instagram.android"
TT_PKG = "com.zhiliaoapp.musically"


def _ig_el(rid: str, **kwargs) -> Element:
    return Element(resource_id=f"{IG_PKG}:id/{rid}", **kwargs)


def _tt_el(rid: str, **kwargs) -> Element:
    return Element(resource_id=f"{TT_PKG}:id/{rid}", **kwargs)


def _base_spec(**overrides) -> dict:
    body = {
        "proto": 1,
        "job_id": "rt-job-1",
        "brand": "Pottery Clips",
        "brand_id": "pottery-brand-001",
        "user": 11,
        "proxy_id": "proxy-1",
        "profile_id": "prof-1",
        "platform": "tiktok",
        "account_handle": "potteryclips01",
        "day_index": 2,
        "targets": {"watch_time_s": 600, "likes": 4, "saves": 1, "follows": 1, "comments": 0},
        "search_queries": ["pottery wheel"],
        "niche_keywords": ["pottery"],
    }
    body.update(overrides)
    return body


# ---------------------------------------------------------------------------
# RT-070: Off-limits GTA 6 Clips normalization & WarmupSpec.from_json bypasses
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "variant",
    [
        "a71775cde9e44208b00c71b2be00fdce",
        "A71775CDE9E44208B00C71B2BE00FDCE",
        "a71775cd",
        "a71775cde9e4",
        "gta6",
        "GTA 6 Clips",
        "GTA-6",
        "GTA_VI",
        "GTA VI Clips",
        "gtavi",
        "grandtheftauto",
        "Grand Theft Auto VI",
        "ＧＴＡ　６",
        "ＧＴＡ　ＶＩ",
        "g\u200bt\u200ba 6",
        "\u202egta6\u202c",
        "G T A 6",
    ],
)
def test_rt070_is_off_limits_brand_catches_obfuscated_variants(variant: str) -> None:
    assert niche_core.is_off_limits_brand(variant) is True, f"Missed off-limits variant: {variant!r}"
    assert niche_core.niche_terms(variant, ["gta6", "rockstar"]) == set()
    assert niche_core.is_niche("gta 6 trailer", variant, ["gta6"]) is False


@pytest.mark.parametrize(
    "overrides",
    [
        {"brand_id": "a71775cd", "brand": "Harmless Name"},
        {"brand_id": "a71775cde9e4", "brand": "Harmless Name"},
        {"brand_id": "benign-uuid-1234", "brand": "GTA 6 Clips"},
        {"brand_id": "benign-uuid-1234", "brand": "GTA VI Official"},
        {"brand_id": "benign-uuid-1234", "brand": "Grand Theft Auto"},
        {"brand_id": "benign-uuid-1234", "brand": "ＧＴＡ　６"},
        {"brand_id": "g\u200bta6", "brand": "Benign"},
    ],
)
def test_rt070_warmup_spec_from_json_rejects_off_limits_brand_id_and_name(overrides: dict) -> None:
    with pytest.raises(RobotError, match="off-limits"):
        WarmupSpec.from_json(_base_spec(**overrides))


def test_rt070_non_off_limits_brands_remain_allowed() -> None:
    for ok in ("a3fbbea9b9fb493bb1473577aa94ad95", "f3a1aa5ae667442fb1f2b799ccad30c7", "vtubers", "pottery"):
        assert niche_core.is_off_limits_brand(ok) is False


# ---------------------------------------------------------------------------
# RT-073: Non-gaming brand keyword pollution ("2025", GAMING_WORDS)
# ---------------------------------------------------------------------------


def test_rt073_usable_word_rejects_pure_digit_years() -> None:
    assert niche_core._usable_word("2025") is False
    assert niche_core._usable_word("2026") is False
    assert niche_core._usable_word("10000") is False
    assert niche_core._usable_word("cs2", min_len=3) is True
    assert niche_core._usable_word("pottery") is True


def test_rt073_niche_keywords_and_own_keywords_never_emit_pure_digits() -> None:
    kw = niche_core.niche_keywords(["gaming highlights 2025", "2025"])
    assert "2025" not in kw
    own = niche_core.own_keywords(["pottery", "2025"], ["pottery highlights 2025", "2025"])
    assert "2025" not in own
    assert "pottery" in own
    assert not (set(own) & set(niche_core.GAMING_WORDS))


def test_rt073_warmup_spec_unknown_non_gaming_brand_not_polluted_with_gaming_words() -> None:
    spec = WarmupSpec.from_json(
        _base_spec(
            brand="Pottery Studio Clips",
            brand_id="pottery-studio-001",
            search_queries=["pottery wheel 2025"],
            niche_keywords=["pottery", "ceramics"],
        )
    )
    leaked = spec.niche_keywords & set(niche_core.GAMING_WORDS)
    assert leaked == set(), f"Gaming words leaked into non-gaming brand: {leaked}"
    assert "2025" not in spec.niche_keywords
    assert "pottery" in spec.niche_keywords
    assert "ceramics" in spec.niche_keywords


def test_rt073_warmup_spec_known_gaming_brand_keeps_gaming_words() -> None:
    spec = WarmupSpec.from_json(
        _base_spec(
            brand="Speed Expedia Clips",
            brand_id="a271b3cbb90546c8af2c937323f58977",
            search_queries=["ishowspeed stream"],
            niche_keywords=["speed"],
        )
    )
    assert "fortnite" in spec.niche_keywords
    assert "ishowspeed" in spec.niche_keywords


# ---------------------------------------------------------------------------
# RT-078: Viral audio attribution & loose vtubers rules
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        "holo nails gel manicure tutorial",
        "rare holo foil pokemon card pull",
        "holo chrome car wrap reveal",
        "rainbow holo glitter makeup look",
        "custom holo stickers unboxing",
    ],
)
def test_rt078_bare_holo_no_longer_matches_vtubers(text: str) -> None:
    assert "holo" not in niche_core.BRANDS["a3fbbea9"]["keywords"]
    assert creators.is_niche(text, "vtubers") is False, f"Bare 'holo' falsely matched: {text!r}"


@pytest.mark.parametrize(
    "text",
    [
        "skateboard ollie down zeta street stairs",
        "local flora and fauna ina national park",
        "mio dancing polka in italy",
        "fubuki vs shion anime edit",
        "miko and ayame shrine festival cosplay",
    ],
)
def test_rt078_noisy_cooccur_pairs_rejected_without_vtuber_anchor(text: str) -> None:
    assert creators.is_niche(text, "vtubers") is False, f"Noisy co-occur pair matched: {text!r}"


@pytest.mark.parametrize(
    "text",
    [
        "hololive english highlight",
        "holoen karaoke stream",
        "holomem collab clip",
        "holostars debut moment",
        "kobo and ollie hilarious collab",
        "kobo and zeta collab",
        "gura laughing with calli",
        "pekora meets miko in minecraft",
    ],
)
def test_rt078_real_vtuber_positives_still_match(text: str) -> None:
    assert creators.is_niche(text, "vtubers") is True, f"Real VTuber clip stopped matching: {text!r}"


def test_rt078_tt_sound_owned_fails_closed_on_empty_creator_and_short_prefix() -> None:
    assert _tt_sound_owned_by_creator("hololive English", "", "hololive_en") is False
    assert _tt_sound_owned_by_creator("hololive English", "   ", "hololive_en") is False
    assert _tt_sound_owned_by_creator("hololive English", "hol", "hololive_en") is False
    assert _tt_sound_owned_by_creator("bobby_vtuber", "bob", "bobby_vtuber") is False
    assert _tt_sound_owned_by_creator("miko_clips", "mik", "miko_clips") is False
    # Exact match and long legitimate display-name prefix still work.
    assert _tt_sound_owned_by_creator("HololiveFan", "HololiveFan Clips", "randomvtubersclip") is True
    assert _tt_sound_owned_by_creator("hololiveDreams", "hololiveDreams English Account", "hololivedreams_en_") is True


def test_rt078_ig_viral_audio_quarantined_from_sig_text() -> None:
    els = [
        _ig_el("clips_viewer_container", desc="Reel by plainchef. Double tap to play or pause.", bounds=(0, 0, 1080, 2150)),
        _ig_el("clips_author_username", text="plainchef", bounds=(48, 1780, 420, 1840)),
        Element(resource_id="", desc="Shirakami Fubuki - Hololive Mix", bounds=(160, 1855, 760, 1900)),
        _ig_el("clips_caption_text", text="Easy garlic butter pasta", bounds=(48, 1920, 820, 1980)),
    ]
    sig = extract_niche_signals("instagram", els, screen_size=(1080, 2460))
    assert "hololive" not in sig.text.casefold()
    assert creators.is_niche(sig.text, "vtubers", creator_handle=sig.primary_handle) is False
    assert any("Shirakami Fubuki" in h for h in sig.hints)


def test_rt078_tt_viral_song_and_empty_creator_sound_quarantined_from_sig_text() -> None:
    # Off-niche creator using licensed VTuber track in :id/ptm
    els = [
        _tt_el("title", text="Bob Kitchen", bounds=(48, 1720, 420, 1775)),
        _tt_el("desc", text="Crispy fried chicken recipe", bounds=(48, 1790, 780, 1860)),
        _tt_el("ptm", text="SSS - Hololive Idol Project", bounds=(48, 1975, 760, 2020)),
    ]
    sig = extract_niche_signals("tiktok", els, creator="Bob Kitchen", caption="Crispy fried chicken recipe")
    assert "hololive" not in sig.text.casefold()
    assert creators.is_niche(sig.text, "vtubers", creator_handle=sig.primary_handle) is False
    assert any("Hololive Idol Project" in h for h in sig.hints)

    # Empty creator must NEVER inherit stranger's original sound handle or text
    els_empty = [
        _tt_el("desc", text="Morning commute vlog", bounds=(48, 1790, 780, 1860)),
        _tt_el("psc", desc="original sound - hololive_en by hololive English", bounds=(48, 1920, 780, 1970)),
    ]
    sig_empty = extract_niche_signals("tiktok", els_empty, creator="", caption="Morning commute vlog")
    assert "hololive_en" not in sig_empty.handles
    assert "hololive" not in sig_empty.text.casefold()
    assert creators.is_niche(sig_empty.text, "vtubers", creator_handle=sig_empty.primary_handle) is False


# ---------------------------------------------------------------------------
# RT-079: Own-account handle normalization bypasses
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("@vtubersclips70\ufff4", "vtubersclips70"),
        ("@vtubersclips70\ufffc", "vtubersclips70"),
        ("＠ＶＴｕｂｅｒｓＣｌｉｐｓ７０", "vtubersclips70"),
        ("  @  vtubersclips70  ", "vtubersclips70"),
        ("https://www.instagram.com/vtubersclips70/reels/", "vtubersclips70"),
        ("/vtubersclips70/reels", "vtubersclips70"),
        ("https://www.tiktok.com/@vtubersclips70/video/7234567890123456789?lang=en", "vtubersclips70"),
        ("https://www.youtube.com/@VTubersClips90/shorts", "vtubersclips90"),
        ("https://www.youtube.com/@VTubersClips90/videos", "vtubersclips90"),
        ("/@VTubersClips90/shorts?feature=share", "vtubersclips90"),
        ("handle:/@VTubersClips90", "vtubersclips90"),
    ],
)
def test_rt079_norm_handle_closes_unicode_badge_and_url_bypasses(raw: str, expected: str) -> None:
    assert niche_core.norm_handle(raw) == expected
    assert niche_core.is_own_account(raw, {expected}) is True


# ---------------------------------------------------------------------------
# RT-080: learned_creators concurrency, Windows temp leak, ValueError, FYP fail-open
# ---------------------------------------------------------------------------


def test_rt080_corrupt_version_and_matched_count_never_raise_value_error(tmp_path: Path) -> None:
    store = tmp_path / "learned_creators.json"
    store.write_text(json.dumps({"version": "not-an-int", "brands": {}}), encoding="utf-8")
    assert niche_core.load_learned_handles("vtubers", platform="tiktok", path=store) == set()
    assert niche_core.observe_matched_clip("vtubers", "tiktok", "@clipper_a", "c1", min_clips=1, path=store) is False

    # Malformed matched_count on an already approved entry must not raise ValueError.
    store.write_text(
        json.dumps(
            {
                "version": 1,
                "brands": {
                    "vtubers": {
                        "approved": {
                            "tiktok:clipper_a": {
                                "handle": "clipper_a",
                                "platform": "tiktok",
                                "matched_count": "corrupt",
                            }
                        },
                        "candidates": {
                            "tiktok:clipper_a": {
                                "handle": "clipper_a",
                                "platform": "tiktok",
                                "clip_ids": ["c1", "c2", "c3"],
                                "sample_captions": [],
                            }
                        },
                        "rejected": [],
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    assert niche_core.observe_matched_clip("vtubers", "tiktok", "@clipper_a", "c4", min_clips=3, path=store) is False
    reloaded = json.loads(store.read_text(encoding="utf-8"))
    assert reloaded["brands"]["vtubers"]["approved"]["tiktok:clipper_a"]["matched_count"] == 4


def test_rt080_write_learned_store_cleans_temp_on_failure_and_retries_permission_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = tmp_path / "learned_creators.json"
    real_replace = os.replace

    # 1. Permanent OSError during os.replace must NOT leak .tmp files.
    def always_fail(_src, _dst):
        raise PermissionError("locked")

    monkeypatch.setattr(niche_core.os, "replace", always_fail)
    assert niche_core.observe_matched_clip("vtubers", "tiktok", "@clipper_b", "c1", min_clips=1, path=store) is False
    assert list(tmp_path.glob("*.tmp")) == []

    # 2. Transient PermissionError on first 2 attempts retries and succeeds cleanly.
    attempts = {"n": 0}

    def flaky_replace(src, dst):
        attempts["n"] += 1
        if attempts["n"] <= 2:
            raise PermissionError("transient AV lock")
        return real_replace(src, dst)

    monkeypatch.setattr(niche_core.os, "replace", flaky_replace)
    assert niche_core.observe_matched_clip("vtubers", "tiktok", "@clipper_c", "c1", min_clips=1, path=store) is True
    assert attempts["n"] == 3
    assert niche_core.load_learned_handles("vtubers", platform="tiktok", path=store) == {"clipper_c"}
    assert list(tmp_path.glob("*.tmp")) == []


def test_rt080_concurrent_observe_matched_clip_loses_zero_updates(tmp_path: Path) -> None:
    store = tmp_path / "learned_creators.json"
    handles = [f"clipper_{i:02d}" for i in range(12)]

    def worker(idx: int) -> None:
        h = handles[idx]
        for clip_n in range(3):
            niche_core.observe_matched_clip(
                "vtubers",
                "tiktok",
                h,
                f"clip_{idx}_{clip_n}",
                caption=f"Hololive {idx} {clip_n}",
                min_clips=3,
                path=store,
            )

    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        futs = [pool.submit(worker, i) for i in range(len(handles))]
        for f in futs:
            f.result()

    loaded = niche_core.load_learned_handles("vtubers", platform="tiktok", path=store)
    assert loaded == set(handles), f"Lost concurrent updates: missing {set(handles) - loaded}"
    assert list(tmp_path.glob("*.tmp")) == []


def test_rt080_evaluate_fyp_niche_ratio_fails_closed() -> None:
    # Empty readable samples -> must fail closed!
    empty = evaluate_fyp_niche_ratio([], {"hololive"})
    assert empty["ok"] is False
    assert empty["ratio"] == 0.0

    # Blank-only samples -> must fail closed!
    blank = evaluate_fyp_niche_ratio(["", "   "], {"hololive"})
    assert blank["ok"] is False

    # Fewer than min_samples -> must fail closed even if 100% matched!
    short = evaluate_fyp_niche_ratio(["hololive clip", "hololive clip"], {"hololive"}, min_samples=3)
    assert short["ok"] is False
    assert short["samples"] == 2

    # No keywords and no matcher -> must fail closed!
    no_kw = evaluate_fyp_niche_ratio(["pasta", "dogs", "cars"], set(), matcher=None)
    assert no_kw["ok"] is False
    assert no_kw["ratio"] == 0.0

    # Sufficient passing samples still pass!
    passing = evaluate_fyp_niche_ratio(["hololive 1", "hololive 2", "pasta"], {"hololive"}, min_ratio=0.60, min_samples=3)
    assert passing["ok"] is True

"""Unit and offline integration tests for opt-in free local CPU image niche check (Option 2)."""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from PIL import Image

from robotapp.adb import AdbLinkLostError
from robotapp.errors import NeedsHuman
from robotapp.fake import FakePhone, fake_guard
from robotapp.ui import Element
from robotapp.warmup import feed_enrich, niche_image, nichebench
from robotapp.warmup.base import SessionCutoff, WarmupSessionDriver, WarmupSpec
from robotapp.warmup.niche_image import (
    IMAGE_CHECK_ENV,
    PROMPTS_NPZ_PATH,
    ImageCheckResult,
    LocalImageNicheClassifier,
    WdTagIndex,
    crop_video_canvas,
    frame_has_content,
    is_image_check_enabled,
    is_vtuber_character_tag,
    score_wd_probabilities,
    supports_brand,
)
from robotapp.window import LockHeld, OutsideWindow

IG_PKG = "com.instagram.android"
TT_PKG = "com.zhiliaoapp.musically"
YT_PKG = "com.google.android.youtube"


def _rich_image(size: tuple[int, int] = (160, 160)) -> Image.Image:
    w, h = size
    xs = np.linspace(0, 255, w, dtype=np.uint8)
    ys = np.linspace(0, 255, h, dtype=np.uint8)
    xv, yv = np.meshgrid(xs, ys)
    arr = np.stack((xv, yv, (xv // 2 + yv // 2).astype(np.uint8)), axis=-1)
    return Image.fromarray(arr, mode="RGB")


def _synthetic_wd_index() -> WdTagIndex:
    names = (
        "virtual_youtuber",
        "hololive_idol_uniform",
        "cosplay",
        "realistic",
        "no_humans",
        "1girl",
        "1boy",
        "shirakami_fubuki",
        "roboco-san",
        "hu_tao_(genshin_impact)",
        "hoshina_hikaru",
    )
    return WdTagIndex(
        names=names,
        vt_idx=0,
        holo_uniform_idx=1,
        cosplay_idx=2,
        realistic_idx=3,
        no_humans_idx=4,
        humanoid_indices=(5, 6),
        vt_char_indices=(7, 8),
        non_vt_char_indices=(9, 10),
    )


def _ig_player_elements(author: str = "holosolus", caption: str = "we just gotta lock in…") -> list[Element]:
    return [
        Element(
            resource_id=f"{IG_PKG}:id/clips_viewer_container",
            desc=f"Reel by {author}. Double tap to play or pause.",
            bounds=(0, 0, 1080, 2150),
        ),
        Element(resource_id=f"{IG_PKG}:id/clips_video_container", bounds=(0, 0, 1080, 2150)),
        Element(resource_id=f"{IG_PKG}:id/like_button", desc="Like", bounds=(940, 1400, 1060, 1500), clickable=True),
        Element(resource_id=f"{IG_PKG}:id/clips_author_username", text=author, bounds=(48, 1780, 440, 1840)),
        Element(resource_id=f"{IG_PKG}:id/clips_caption_text", text=caption, bounds=(48, 1880, 860, 1950)),
    ]


def _tt_player_elements(title: str = "mysteryclipper", caption: str = "no way lol") -> list[Element]:
    return [
        Element(resource_id=f"{TT_PKG}:id/player_view", desc="Video", bounds=(0, 0, 1080, 2150)),
        Element(desc="Like video. 42 likes", bounds=(940, 1300, 1060, 1400), clickable=True),
        Element(resource_id=f"{TT_PKG}:id/title", text=title, bounds=(48, 1720, 460, 1775)),
        Element(resource_id=f"{TT_PKG}:id/desc", text=caption, bounds=(48, 1800, 820, 1890)),
    ]


def _yt_shorts_elements(handle: str = "@mysteryclipper", title: str = "no way lol") -> list[Element]:
    return [
        Element(resource_id=f"{YT_PKG}:id/reel_watch_fragment_root", bounds=(0, 108, 1080, 2196)),
        Element(resource_id=f"{YT_PKG}:id/reel_player_overlay_root", bounds=(0, 108, 1080, 2196)),
        Element(resource_id=f"{YT_PKG}:id/reel_watch_player", bounds=(0, 108, 1080, 2196)),
        Element(resource_id=f"{YT_PKG}:id/reel_play_pause_button", desc="Pause video", bounds=(400, 900, 680, 1180)),
        Element(desc="Like this video", bounds=(940, 1400, 1060, 1500), clickable=True),
        Element(text=handle, desc=handle, bounds=(48, 1780, 460, 1840)),
        Element(text=title, desc=title, bounds=(48, 1860, 820, 1930)),
    ]


class _LiveScreenStub:
    def __init__(self, frame: Image.Image | None = None, *, verify_exc: Exception | None = None) -> None:
        self._frame = frame
        self._verify_exc = verify_exc
        self.verify_calls = 0
        self.capture_calls = 0

    def size(self) -> tuple[int, int]:
        return (1080, 2460)

    def verify(self) -> None:
        self.verify_calls += 1
        if self._verify_exc is not None:
            raise self._verify_exc

    def capture_frame(self):
        self.capture_calls += 1
        if self._frame is None:
            return None
        rgb = np.asarray(self._frame.convert("RGB"), dtype=np.uint8)
        bgr = np.ascontiguousarray(rgb[:, :, ::-1])
        return bgr, 0.0, "stub"


class _StubClassifier:
    def __init__(self, result: ImageCheckResult, *, ready: bool = True, raise_exc: Exception | None = None) -> None:
        self._result = result
        self._ready = ready
        self._raise_exc = raise_exc
        self.calls: list[str] = []

    def is_ready(self) -> bool:
        return self._ready

    def _warn_once_missing(self) -> None:
        return None

    def classify_frame(self, frame, *, brand: str = "vtubers", already_cropped: bool = False) -> ImageCheckResult:
        self.calls.append(brand)
        if self._raise_exc is not None:
            raise self._raise_exc
        return self._result


# ---------------------------------------------------------------------------
# Off switch, brand scope, prompt artifact, tag audit, and preprocessing
# ---------------------------------------------------------------------------


def test_off_switch_defaults_off_and_toggles(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(IMAGE_CHECK_ENV, raising=False)
    assert is_image_check_enabled() is False
    for off_val in ("", "0", "false", "no", "off", "disabled"):
        monkeypatch.setenv(IMAGE_CHECK_ENV, off_val)
        assert is_image_check_enabled() is False
    for on_val in ("1", "true", "YES", "on"):
        monkeypatch.setenv(IMAGE_CHECK_ENV, on_val)
        assert is_image_check_enabled() is True


def test_brand_scoping_allows_only_vtubers() -> None:
    assert supports_brand("vtubers") is True
    assert supports_brand("VTubers Clips") is True
    assert supports_brand("a3fbbea9b9fb493bb1473577aa94ad95") is True
    for other in ("", "speed", "timmy", "g2g", "a271b3cb", "42637bcb", "f3a1aa5a", "a71775cde9e44208b00c71b2be00fdce", "gta 6 clips"):
        assert supports_brand(other) is False


def test_precomputed_clip_prompts_artifact_is_valid() -> None:
    assert PROMPTS_NPZ_PATH.is_file()
    data = np.load(PROMPTS_NPZ_PATH)
    pos = np.asarray(data["pos_embeds"], dtype=np.float32)
    neg = np.asarray(data["neg_embeds"], dtype=np.float32)
    assert pos.shape == (5, 512)
    assert neg.shape == (9, 512)
    assert np.all(np.isfinite(pos)) and np.all(np.isfinite(neg))
    assert np.allclose(np.linalg.norm(pos, axis=1), 1.0, atol=1e-4)
    assert np.allclose(np.linalg.norm(neg, axis=1), 1.0, atol=1e-4)


def test_vtuber_character_tag_audit_blocks_non_vtuber_substrings() -> None:
    for good in (
        "shirakami_fubuki",
        "shirakami_fubuki_(1st_costume)",
        "roboco-san",
        "koseki_bijou",
        "kobo_kanaeru",
        "irys_(hololive)",
        "kuzuha_(nijisanji)",
        "shigure_ui_(vtuber)",
        "takodachi_(ninomae_ina'nis)",
    ):
        assert is_vtuber_character_tag(good) is True, good

    for bad in (
        "takamori_aiko",  # Idolmaster ship-name substring trap
        "hu_tao_(genshin_impact)",
        "qiqi_(genshin_impact)",
        "hoshina_hikaru",  # Precure
        "uzumaki_naruto",
        "gojo_satoru",
        "hatsune_miku",
        "vtuber_clips",
        "hololive_production",
    ):
        assert is_vtuber_character_tag(bad) is False, bad


def test_crop_video_canvas_and_blank_frame_guard() -> None:
    portrait = _rich_image((1080, 2460))
    cropped = crop_video_canvas(portrait)
    assert cropped.size[0] < 1080 and cropped.size[1] < 2460
    assert frame_has_content(cropped) is True

    small = _rich_image((160, 160))
    assert crop_video_canvas(small).size == (160, 160)

    black = Image.new("RGB", (160, 160), (0, 0, 0))
    white = Image.new("RGB", (160, 160), (255, 255, 255))
    assert frame_has_content(black) is False
    assert frame_has_content(white) is False


# ---------------------------------------------------------------------------
# Stage-2 WD-Tagger scoring & all 5 precision-first safety vetoes
# ---------------------------------------------------------------------------


def test_wd_scoring_accepts_clear_vtuber_and_enforces_all_five_vetoes() -> None:
    idx = _synthetic_wd_index()

    # Clean Shirakami Fubuki hit (holosolus style)
    p = np.zeros(len(idx.names), dtype=np.float32)
    p[idx.vt_idx] = 0.97
    p[5] = 0.99  # 1girl
    p[7] = 0.96  # shirakami_fubuki
    matched, sc, tag, veto = score_wd_probabilities(p, idx)
    assert matched is True and sc >= 0.96 and tag in {"virtual_youtuber", "shirakami_fubuki"} and veto == ""

    # Veto 1: cosplay >= 0.40 (taotan cos Hakos Baelz wig trap)
    p_cos = p.copy()
    p_cos[idx.cosplay_idx] = 0.68
    m, sc, _, veto = score_wd_probabilities(p_cos, idx)
    assert m is False and sc == 0.0 and veto.startswith("cosplay:")

    # Veto 2: realistic >= 0.35
    p_real = p.copy()
    p_real[idx.realistic_idx] = 0.58
    m, sc, _, veto = score_wd_probabilities(p_real, idx)
    assert m is False and sc == 0.0 and veto.startswith("realistic:")

    # Veto 3: no_humans >= 0.45 (Chiikawa store display trap)
    p_chiikawa = np.zeros(len(idx.names), dtype=np.float32)
    p_chiikawa[idx.vt_idx] = 0.60
    p_chiikawa[idx.no_humans_idx] = 0.56
    m, sc, _, veto = score_wd_probabilities(p_chiikawa, idx)
    assert m is False and sc == 0.0 and veto.startswith("no_humans:")

    # Veto 4: non-VTuber character >= 0.45 beats VTuber character (Genshin Impact / Precure trap)
    p_genshin = np.zeros(len(idx.names), dtype=np.float32)
    p_genshin[idx.vt_idx] = 0.65
    p_genshin[5] = 0.95  # 1girl
    p_genshin[9] = 0.99  # hu_tao_(genshin_impact)
    m, sc, _, veto = score_wd_probabilities(p_genshin, idx)
    assert m is False and sc == 0.0 and veto.startswith("non_vtuber_char:hu_tao_(genshin_impact):")

    # Veto 5: missing humanoid avatar subject without strong VTuber character match
    p_nosubj = np.zeros(len(idx.names), dtype=np.float32)
    p_nosubj[idx.vt_idx] = 0.62
    p_nosubj[5] = 0.08  # 1girl too low
    m, sc, _, veto = score_wd_probabilities(p_nosubj, idx)
    assert m is False and sc == 0.0 and veto.startswith("no_avatar_subject:")

    # Strong VTuber character override passes even if 1girl is low (e.g. tight chibi/mascot crop)
    p_override = p_nosubj.copy()
    p_override[8] = 0.88  # roboco-san
    m, sc, tag, veto = score_wd_probabilities(p_override, idx)
    assert m is True and sc == pytest.approx(0.88, abs=1e-4) and tag == "roboco-san" and veto == ""


def test_classifier_stage1_reject_skips_stage2_and_missing_models_fail_closed(tmp_path: Path) -> None:
    # Missing weights fail closed with zero exception
    clf_missing = LocalImageNicheClassifier(model_dir=tmp_path / "empty_models")
    assert clf_missing.is_ready() is False
    res_missing = clf_missing.classify_frame(_rich_image(), brand="vtubers")
    assert res_missing.matched is False and res_missing.stage == "unavailable"

    # Stage-1 reject short-circuits before Stage-2 is ever invoked
    clf = LocalImageNicheClassifier(model_dir=tmp_path)
    stage2_calls = 0

    def _fake_s1() -> bool:
        return True

    def _fake_s2() -> bool:
        nonlocal stage2_calls
        stage2_calls += 1
        return True

    clf._ensure_stage1 = _fake_s1  # type: ignore[method-assign]
    clf._ensure_stage2 = _fake_s2  # type: ignore[method-assign]
    clf._run_stage1_clip_margin = lambda _im: -0.01  # type: ignore[method-assign]
    res = clf.classify_frame(_rich_image(), brand="vtubers")
    assert res.matched is False and res.stage == "stage1_clip_reject"
    assert stage2_calls == 0

    # Multi-frame early-exits on first match
    margins = iter([-0.01, 0.065, 0.080])
    idx = _synthetic_wd_index()
    p_hit = np.zeros(len(idx.names), dtype=np.float32)
    p_hit[idx.vt_idx] = 0.97
    p_hit[5] = 0.99
    p_hit[7] = 0.96
    clf._wd_index = idx
    clf._run_stage1_clip_margin = lambda _im: next(margins)  # type: ignore[method-assign]
    clf._run_stage2_wd_probs = lambda _im: p_hit  # type: ignore[method-assign]

    res_multi = clf.classify_frames([_rich_image(), _rich_image(), _rich_image()], brand="vtubers")
    assert res_multi.matched is True
    assert res_multi.frames_checked == 2
    assert res_multi.reason.startswith("image:")


# ---------------------------------------------------------------------------
# feed_enrich.py, base.py, and nichebench.py hook integration
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("platform", "elements_fn", "creator", "caption"),
    [
        ("instagram", _ig_player_elements, "holosolus", "we just gotta lock in…"),
        ("tiktok", _tt_player_elements, "mysteryclipper", "no way lol"),
        ("youtube", _yt_shorts_elements, "@mysteryclipper", "no way lol"),
    ],
)
def test_enrich_feed_niche_image_hook_off_by_default_and_works_when_enabled(
    monkeypatch: pytest.MonkeyPatch,
    platform: str,
    elements_fn,
    creator: str,
    caption: str,
) -> None:
    els = elements_fn(creator, caption)
    stub_hit = _StubClassifier(
        ImageCheckResult(matched=True, reason="image:shirakami_fubuki:0.97", stage="stage2_wd_hit", wd_score=0.97, frames_checked=1)
    )
    screen = _LiveScreenStub(_rich_image((1080, 2460)))

    # 1. Default OFF (env unset): never runs image check.
    monkeypatch.delenv(IMAGE_CHECK_ENV, raising=False)
    res_off = feed_enrich.enrich_feed_niche(
        platform,
        screen,
        els,
        brand="vtubers",
        creator=creator,
        caption=caption,
        allow_tap_expand=False,
        allow_ocr=False,
        image_classifier=stub_hit,
    )
    assert res_off.reason == "" and res_off.source == "none" and res_off.image_used is False
    assert stub_hit.calls == [] and screen.capture_calls == 0

    # 2. Explicitly enabled via env switch: runs on live screen and catches the miss.
    monkeypatch.setenv(IMAGE_CHECK_ENV, "1")
    res_on = feed_enrich.enrich_feed_niche(
        platform,
        screen,
        els,
        brand="vtubers",
        creator=creator,
        caption=caption,
        allow_tap_expand=False,
        allow_ocr=False,
        image_classifier=stub_hit,
    )
    assert res_on.reason == "image:shirakami_fubuki:0.97"
    assert res_on.source == "local_image"
    assert res_on.image_used is True
    assert screen.verify_calls == 1 and screen.capture_calls == 1

    # 3. Explicit allow_image_check=False overrides env switch (e.g. test_mode / replay).
    res_blocked = feed_enrich.enrich_feed_niche(
        platform,
        screen,
        els,
        brand="vtubers",
        creator=creator,
        caption=caption,
        allow_tap_expand=False,
        allow_ocr=False,
        allow_image_check=False,
        image_classifier=stub_hit,
    )
    assert res_blocked.reason == "" and res_blocked.image_used is False


def test_enrich_feed_niche_image_hook_propagates_fatal_stops_and_guards_ads(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(IMAGE_CHECK_ENV, "1")
    els = _ig_player_elements()

    # Propagates every _FATAL_STOP from screen.verify() or classifier
    for exc in (
        SessionCutoff("cutoff", "stop"),
        NeedsHuman("captcha"),
        OutsideWindow("closed"),
        LockHeld("held"),
        AdbLinkLostError("screencap", 1, "device offline"),
    ):
        screen = _LiveScreenStub(_rich_image((1080, 2460)), verify_exc=exc)
        stub = _StubClassifier(ImageCheckResult(matched=False, stage="stage1_clip_reject"))
        with pytest.raises(type(exc)):
            feed_enrich.enrich_feed_niche(
                "instagram",
                screen,
                els,
                brand="vtubers",
                creator="holosolus",
                caption="we just gotta lock in…",
                allow_tap_expand=False,
                allow_ocr=False,
                image_classifier=stub,
            )

    # Non-fatal RuntimeError fails closed cleanly (self-healing)
    screen_ok = _LiveScreenStub(_rich_image((1080, 2460)))
    stub_boom = _StubClassifier(
        ImageCheckResult(matched=False),
        raise_exc=RuntimeError("onnx runtime transient error"),
    )
    res_heal = feed_enrich.enrich_feed_niche(
        "instagram",
        screen_ok,
        els,
        brand="vtubers",
        creator="holosolus",
        caption="we just gotta lock in…",
        allow_tap_expand=False,
        allow_ocr=False,
        image_classifier=stub_boom,
    )
    assert res_heal.reason == "" and res_heal.source == "none"

    # Never runs on Sponsored ads
    ad_els = [*els, Element(text="Sponsored", bounds=(48, 1700, 240, 1740))]
    stub_ad = _StubClassifier(ImageCheckResult(matched=True, reason="image:virtual_youtuber:0.99", frames_checked=1))
    res_ad = feed_enrich.enrich_feed_niche(
        "instagram",
        _LiveScreenStub(_rich_image((1080, 2460))),
        ad_els,
        brand="vtubers",
        creator="holosolus",
        caption="we just gotta lock in…",
        allow_tap_expand=False,
        allow_ocr=False,
        image_classifier=stub_ad,
    )
    assert res_ad.reason == "" and stub_ad.calls == []

    # Never runs when time budget < 10s
    now = datetime(2026, 12, 16, 4, 54, 55)
    res_tight = feed_enrich.enrich_feed_niche(
        "instagram",
        _LiveScreenStub(_rich_image((1080, 2460))),
        els,
        brand="vtubers",
        creator="holosolus",
        caption="we just gotta lock in…",
        allow_tap_expand=False,
        allow_ocr=False,
        image_classifier=stub_ad,
        deadline=now + timedelta(seconds=5),
        now=lambda: now,
    )
    assert res_tight.reason == "" and stub_ad.calls == []

    # Replay/FakeScreen classes never trigger screencap
    class FakeScreen:
        def size(self):
            return (1080, 2460)

        def capture_frame(self):
            raise AssertionError("FakeScreen must never capture frames")

    res_fake = feed_enrich.enrich_feed_niche(
        "instagram",
        FakeScreen(),
        els,
        brand="vtubers",
        creator="holosolus",
        caption="we just gotta lock in…",
        allow_tap_expand=False,
        allow_ocr=False,
        image_classifier=stub_ad,
    )
    assert res_fake.reason == "" and stub_ad.calls == []


def test_driver_clip_kind_and_learned_creators_isolation(tmp_path: Path) -> None:
    spec = WarmupSpec(
        job_id="job-vt-img",
        brand="vtubers",
        brand_id="a3fbbea9b9fb493bb1473577aa94ad95",
        user=11,
        proxy_id="",
        profile_id="prof-vt",
        platform="instagram",
        day_index=1,
        targets={"watch_time_s": 60},
        niche_keywords={"vtuber", "hololive"},
        test_mode=True,
    )
    learned_path = tmp_path / "learned_creators.json"
    driver = WarmupSessionDriver(
        spec,
        FakePhone(),
        SimpleNamespace(size=lambda: (1080, 2460)),
        emit=lambda _ev: None,
        learned_creators_path=learned_path,
    )

    # Without image_reason, sparse text is off-niche
    assert driver.clip_kind("holosolus we just gotta lock in", creator="holosolus") == "off"
    # With image_reason, clip_kind treats it as niche
    assert (
        driver.clip_kind(
            "holosolus we just gotta lock in",
            creator="holosolus",
            image_reason="image:shirakami_fubuki:0.97",
        )
        == "niche"
    )
    # Image-only clips MUST NEVER auto-promote into learned_creators.json (no feedback loop!)
    for idx in range(5):
        promoted = driver.observe_niche_clip(
            creator="holosolus",
            caption=f"clip {idx} we just gotta lock in",
            niche_text=f"holosolus clip {idx} we just gotta lock in",
            clip_id=f"ig:holosolus:{idx}",
        )
        assert promoted is False
    assert not learned_path.exists()

    # nichebench.score_feed credits image_reason items
    res = SimpleNamespace(feed_total=0, feed_hits=0)
    nichebench.score_feed(
        res,
        [
            {"id": "1", "creator": "holosolus", "text": "holosolus we just gotta lock in", "image_reason": "image:shirakami_fubuki:0.97"},
            {"id": "2", "creator": "randomperson", "text": "randomperson christmas cookies recipe", "image_reason": ""},
        ],
        limit=10,
    )
    assert res.feed_total == 2 and res.feed_hits == 1


def test_search_stream_watch_item_uses_opt_in_image_hook_and_propagates_fatal_stop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from robotapp.adb import AdbPhone
    from robotapp.warmup import search_stream

    spec = WarmupSpec(
        job_id="job-ss-img",
        brand="vtubers",
        brand_id="a3fbbea9b9fb493bb1473577aa94ad95",
        user=11,
        proxy_id="",
        profile_id="prof-vt",
        platform="instagram",
        day_index=1,
        targets={"watch_time_s": 60},
        niche_keywords={"vtuber", "hololive"},
        test_mode=False,
    )
    live_phone = object.__new__(AdbPhone)
    screen = _LiveScreenStub(_rich_image((1080, 2460)))
    driver = WarmupSessionDriver(spec, live_phone, screen, emit=lambda _ev: None, sleep=lambda _s: None)
    driver.watch_slice_loop = lambda seconds: float(seconds)  # type: ignore[method-assign]
    els = _ig_player_elements("holosolus", "we just gotta lock in…")

    # 1. Default OFF: clip is classified off-niche.
    monkeypatch.delenv(IMAGE_CHECK_ENV, raising=False)
    kind_off, _ = search_stream._watch_item(
        driver,
        els,
        "holosolus",
        "we just gotta lock in…",
        watch_left=30.0,
        metadata=lambda _e: ("holosolus", "we just gotta lock in…"),
        like_button=lambda _e: None,
    )
    assert kind_off == "off"

    # 2. Enabled: mocked image check catches holosolus as niche.
    monkeypatch.setenv(IMAGE_CHECK_ENV, "1")
    monkeypatch.setattr(
        niche_image,
        "check_live_screen_niche",
        lambda _scr, *, brand, **_kw: ImageCheckResult(
            matched=True, reason="image:shirakami_fubuki:0.97", stage="stage2_wd_hit", wd_score=0.97, frames_checked=1
        ),
    )
    kind_on, _ = search_stream._watch_item(
        driver,
        els,
        "holosolus",
        "we just gotta lock in…",
        watch_left=120.0,
        metadata=lambda _e: ("holosolus", "we just gotta lock in…"),
        like_button=lambda _e: None,
    )
    assert kind_on == "niche"

    # 3. Fatal safety stop propagates out of search_stream._watch_item.
    def _raise_stop(_scr, *, brand, **_kw):
        raise OutsideWindow("outside warmup window")

    monkeypatch.setattr(niche_image, "check_live_screen_niche", _raise_stop)
    with pytest.raises(OutsideWindow):
        search_stream._watch_item(
            driver,
            els,
            "holosolus",
            "we just gotta lock in…",
            watch_left=30.0,
            metadata=lambda _e: ("holosolus", "we just gotta lock in…"),
            like_button=lambda _e: None,
        )


# ---------------------------------------------------------------------------
# Optional real-ONNX integration check on saved frames (skipped if weights absent)
# ---------------------------------------------------------------------------


_HOLOSOLUS_FRAME = Path(
    r"C:\Users\child\PROJECTS\RobotApp-nsf2-fix\data\nichebench\20261215-234607-798551-instagram-fx_b6_ig_stream_2\playback_crops\watch-009-middle.png"
)
_TAOTAN_COS_FRAME = Path(
    r"C:\Users\child\PROJECTS\RobotApp-nsf2\data\nichebench\20261215-191215-111607-tiktok-pm_tt_stream_1912\playback_crops\watch-008-middle.png"
)
_CHIIKAWA_FULL_SCREEN = Path(r"C:\Users\child\PROJECTS\RobotApp\data\shots\nfp-probe-fail-212518.png")


@pytest.mark.skipif(
    not (
        LocalImageNicheClassifier().is_ready()
        and _HOLOSOLUS_FRAME.is_file()
        and _TAOTAN_COS_FRAME.is_file()
    ),
    reason="local ONNX models or saved frames not present in this environment",
)
def test_real_onnx_cascade_on_saved_holosolus_and_hard_negatives() -> None:
    clf = LocalImageNicheClassifier()

    # Real Phase-2 text miss: holosolus (Shirakami Fubuki Live2D) -> MUST MATCH
    r_holo = clf.classify_frame(_HOLOSOLUS_FRAME, brand="vtubers", already_cropped=True)
    assert r_holo.matched is True
    assert r_holo.stage == "stage2_wd_hit"
    assert r_holo.wd_score >= 0.90
    assert r_holo.reason.startswith("image:")

    # Real cosplay trap: taotan cos (Naruto/Baelz cosplayer) -> MUST REJECT
    r_cos = clf.classify_frame(_TAOTAN_COS_FRAME, brand="vtubers", already_cropped=True)
    assert r_cos.matched is False

    # Real full-res Chiikawa pop-up store screenshot -> MUST REJECT (no_humans veto!)
    chiikawa = next(
        iter(sorted(Path(r"C:\Users\child\PROJECTS\RobotApp\data\shots").glob("nfp-probe-fail-2125*"))),
        None,
    )
    if chiikawa is not None and chiikawa.is_file():
        r_chi = clf.classify_frame(chiikawa, brand="vtubers")
        assert r_chi.matched is False

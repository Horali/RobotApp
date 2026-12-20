"""Unit and offline integration tests for opt-in free local CPU image niche check (Option 2)."""

from __future__ import annotations

import hashlib
import io
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from PIL import Image

from robotapp.adb import AdbLinkLostError, AdbPhone
from robotapp.errors import NeedsHuman, NonRecoverableStop
from robotapp.fake import FakePhone, fake_guard
from robotapp.ui import Element, U2Screen
from robotapp.warmup import feed_enrich, first_post, niche_image, nichebench, organic_feed
from robotapp.warmup.base import SessionCutoff, WarmupSessionDriver, WarmupSpec
from robotapp.warmup.niche_image import (
    IMAGE_CHECK_ENV,
    MODEL_SPECS,
    PROMPTS_NPZ_PATH,
    ImageCheckResult,
    LocalImageNicheClassifier,
    ModelSpec,
    WdTagIndex,
    build_wd_tag_index,
    capture_screen_frame_rgb,
    check_live_screen_niche,
    crop_video_canvas,
    download_models,
    frame_has_content,
    get_image_classifier,
    is_image_check_enabled,
    is_vtuber_character_tag,
    is_vtuber_mascot_tag,
    score_wd_probabilities,
    supports_brand,
    to_pil_rgb,
    unload_image_classifier,
)
from robotapp.window import WIB, LockHeld, OutsideWindow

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


def _png_bytes(image: Image.Image | None = None) -> bytes:
    buf = io.BytesIO()
    (image or _rich_image((160, 160))).save(buf, format="PNG")
    return buf.getvalue()


def _synthetic_wd_index() -> WdTagIndex:
    names = (
        "virtual_youtuber",
        "hololive_idol_uniform",
        "cosplay",
        "realistic",
        "photorealistic",
        "no_humans",
        "1girl",
        "1boy",
        "shirakami_fubuki",
        "roboco-san",
        "hu_tao_(genshin_impact)",
        "hoshina_hikaru",
        "asuna_(blue_archive)",
        "artoria_pendragon_(fate)",
    )
    return WdTagIndex(
        names=names,
        vt_idx=0,
        holo_uniform_idx=1,
        cosplay_idx=2,
        realistic_idx=3,
        photorealistic_idx=4,
        no_humans_idx=5,
        humanoid_indices=(6, 7),
        vt_char_indices=(8, 9),
        non_vt_char_indices=(10, 11, 12, 13),
    )


def _ig_player_elements(author: str = "holosolus", caption: str = "we just gotta lock in…") -> list[Element]:
    els = [
        Element(
            resource_id=f"{IG_PKG}:id/clips_viewer_container",
            desc=f"Reel by {author}. Double tap to play or pause.",
            bounds=(0, 0, 1080, 2150),
        ),
        Element(resource_id=f"{IG_PKG}:id/clips_video_container", bounds=(0, 0, 1080, 2150)),
        Element(resource_id=f"{IG_PKG}:id/like_button", desc="Like", bounds=(940, 1400, 1060, 1500), clickable=True),
        Element(resource_id=f"{IG_PKG}:id/clips_author_username", text=author, bounds=(48, 1780, 440, 1840)),
    ]
    if caption:
        els.append(Element(resource_id=f"{IG_PKG}:id/clips_caption_text", text=caption, bounds=(48, 1880, 860, 1950)))
    return els


def _tt_player_elements(title: str = "mysteryclipper", caption: str = "no way lol") -> list[Element]:
    els = [
        Element(resource_id=f"{TT_PKG}:id/player_view", desc="Video", bounds=(0, 0, 1080, 2150)),
        Element(desc="Like video. 42 likes", bounds=(940, 1300, 1060, 1400), clickable=True),
        Element(resource_id=f"{TT_PKG}:id/title", text=title, bounds=(48, 1720, 460, 1775)),
    ]
    if caption:
        els.append(Element(resource_id=f"{TT_PKG}:id/desc", text=caption, bounds=(48, 1800, 820, 1890)))
    return els


def _yt_shorts_elements(handle: str = "@mysteryclipper", title: str = "no way lol") -> list[Element]:
    els = [
        Element(resource_id=f"{YT_PKG}:id/reel_watch_fragment_root", bounds=(0, 108, 1080, 2196)),
        Element(resource_id=f"{YT_PKG}:id/reel_player_overlay_root", bounds=(0, 108, 1080, 2196)),
        Element(resource_id=f"{YT_PKG}:id/reel_watch_player", bounds=(0, 108, 1080, 2196)),
        Element(resource_id=f"{YT_PKG}:id/reel_play_pause_button", desc="Pause video", bounds=(400, 900, 680, 1180)),
        Element(desc="Like this video", bounds=(940, 1400, 1060, 1500), clickable=True),
        Element(text=handle, desc=handle, bounds=(48, 1780, 460, 1840)),
    ]
    if title:
        els.append(Element(text=title, desc=title, bounds=(48, 1860, 820, 1930)))
    return els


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


class _GuardedPhoneStub:
    def __init__(
        self,
        *,
        guard=None,
        blob: bytes | None = None,
        focus: str = "mCurrentFocus=Window{123 u11 com.instagram.android/com.instagram.mainactivity.MainActivity}",
        fore: tuple[str, int] = (IG_PKG, 11),
        user: int = 11,
    ) -> None:
        self.guard = guard
        self.blob = _png_bytes() if blob is None else blob
        self.focus = focus
        self.fore = fore
        self.user = user
        self.adb = Path("adb.exe")
        self.serial = "0953925324001286"
        self.screencap_timeouts: list[int | None] = []

    def focused_window(self) -> str:
        return self.focus

    def fore_app(self) -> tuple[str, int]:
        return self.fore

    def current_user(self) -> int:
        return self.user

    def screencap_bytes(self, timeout: int = 60) -> bytes:
        if self.guard is not None:
            self.guard.check("take a screenshot")
        self.screencap_timeouts.append(timeout)
        return self.blob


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


def test_brand_scoping_allows_only_vtubers(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ROBOTAPP_ML_NICHE", "0")
    assert supports_brand("vtubers") is True
    assert supports_brand("VTubers Clips") is True
    assert supports_brand("a3fbbea9b9fb493bb1473577aa94ad95") is True
    for other in ("", "speed", "timmy", "g2g", "a271b3cb", "42637bcb", "f3a1aa5a", "a71775cde9e44208b00c71b2be00fdce", "gta 6 clips"):
        assert supports_brand(other) is False


def test_legacy_brand_flag_missing_doc_fallback_and_off_limits_union(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ROBOTAPP_ML_NICHE", "0")
    assert supports_brand("") is False
    assert supports_brand("vtubers") is True
    assert supports_brand("42637bcb") is False
    assert supports_brand("f3a1aa5a") is False
    for off in ("a71775cde9e44208b00c71b2be00fdce", "GTA 6 Clips", "gta6"):
        assert supports_brand(off) is False
    # When the brand doc is missing, legacy keeps the old VTubers-only fallback.
    with monkeypatch.context() as mp:
        mp.setattr(niche_image.brand_files, "find_brand", lambda _raw: None)
        assert supports_brand("vtubers") is True
        assert supports_brand("speed") is False


def test_m1_vision_independent_of_legacy_flag_and_never_falls_through(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv("ROBOTAPP_ML_NICHE", "0")
    assert supports_brand("42637bcb") is False
    assert supports_brand("f3a1aa5a") is False

    state = {"ready": True, "available": False, "raise": False}

    class _FakeML:
        def is_vision_ready(self) -> bool:
            return state["ready"]

        def score_frame(self, frame, *, brand: str, already_cropped: bool = False):
            if state["raise"]:
                raise RuntimeError("ml scoring failed")
            return SimpleNamespace(available=state["available"])

    monkeypatch.setattr(niche_image.niche_ml, "is_ml_niche_enabled", lambda: True)
    monkeypatch.setattr(niche_image.niche_ml, "get_ml_niche_classifier", lambda: _FakeML())
    assert supports_brand("42637bcb") is True
    assert supports_brand("f3a1aa5a") is True
    assert supports_brand("a71775cde9e44208b00c71b2be00fdce") is False
    assert supports_brand("GTA 6 Clips") is False

    legacy_calls: list[str] = []

    def _legacy_spy(self):
        legacy_calls.append("called")
        return None

    monkeypatch.setattr(LocalImageNicheClassifier, "_get_stage1", _legacy_spy)
    clf = LocalImageNicheClassifier(model_dir=tmp_path)
    res_unavailable = clf.classify_frame(_rich_image(), brand="42637bcb")
    assert res_unavailable.matched is False
    assert res_unavailable.stage == "unavailable"
    state["raise"] = True
    res_raised = clf.classify_frame(_rich_image(), brand="42637bcb")
    assert res_raised.matched is False
    assert res_raised.stage == "unavailable"
    assert legacy_calls == []
    # Legacy-enabled VTubers still fail open to CLIP+WD when ML scoring raises.
    res_vtubers = clf.classify_frame(_rich_image(), brand="vtubers")
    assert res_vtubers.stage == "unavailable"
    assert legacy_calls == ["called"]


def test_precomputed_clip_prompts_artifact_is_valid() -> None:
    assert PROMPTS_NPZ_PATH.is_file()
    with np.load(PROMPTS_NPZ_PATH) as data:
        pos = np.asarray(data["pos_embeds"], dtype=np.float32)
        neg = np.asarray(data["neg_embeds"], dtype=np.float32)
    assert pos.shape == (5, 512)
    assert neg.shape == (9, 512)
    assert np.all(np.isfinite(pos)) and np.all(np.isfinite(neg))
    assert np.allclose(np.linalg.norm(pos, axis=1), 1.0, atol=1e-4)
    assert np.allclose(np.linalg.norm(neg, axis=1), 1.0, atol=1e-4)


def test_vtuber_character_tag_audit_mascots_and_non_vtuber_franchises(tmp_path: Path) -> None:
    # Includes previously missed Hololive/Nijisanji/indie/classic VTubers (Medium #1)
    for good in (
        "shirakami_fubuki",
        "shirakami_fubuki_(1st_costume)",
        "roboco-san",
        "koseki_bijou",
        "kobo_kanaeru",
        "irys_(hololive)",
        "kuzuha_(nijisanji)",
        "shigure_ui_(vtuber)",
        "uruha_rushia",
        "uruha_rushia_(1st_costume)",
        "yozora_mel",
        "tsukumo_sana",
        "lize_helesta",
        "ange_katrina",
        "inui_toko",
        "enna_alouette",
        "kaguya_luna",
        "natori_sana",
        "suzuhara_lulu",
        "kaf_(kamitsubaki_studio)",
        "siro_(dennou_shoujo_youtuber_siro)",
    ):
        assert is_vtuber_character_tag(good) is True, good

    # Non-humanoid VTuber mascots are neutral: NOT vt_char and NOT non_vt_char
    for mascot in (
        "bubba_(watson_amelia)",
        "bloop_(gawr_gura)",
        "mr._squeaks_(hakos_baelz)",
        "takodachi_(ninomae_ina'nis)",
        "subaru_duck",
    ):
        assert is_vtuber_mascot_tag(mascot) is True, mascot
        assert is_vtuber_character_tag(mascot) is False, mascot

    # Non-VTuber anime/game franchises stay strictly excluded
    for bad in (
        "takamori_aiko",
        "hu_tao_(genshin_impact)",
        "qiqi_(genshin_impact)",
        "asuna_(blue_archive)",
        "artoria_pendragon_(fate)",
        "hakurei_reimu",
        "pikachu",
        "hoshina_hikaru",
        "uzumaki_naruto",
        "gojou_satoru",
        "hatsune_miku",
        "vtuber_clips",
        "hololive_production",
    ):
        assert is_vtuber_character_tag(bad) is False, bad
        assert is_vtuber_mascot_tag(bad) is False, bad

    # Verify build_wd_tag_index separates vt_chars, neutral mascots, and non_vt_chars cleanly
    tags_csv = tmp_path / "tags.csv"
    tags_csv.write_text(
        "\n".join(
            [
                "tag_id,name,category,count",
                "1,virtual_youtuber,0,1000",
                "2,hololive_idol_uniform,0,500",
                "3,cosplay,0,500",
                "4,realistic,0,500",
                "5,photorealistic,0,500",
                "6,no_humans,0,500",
                "7,1girl,0,500",
                "8,uruha_rushia,4,4285",
                "9,bubba_(watson_amelia),4,900",
                "10,subaru_duck,4,689",
                "11,asuna_(blue_archive),4,8632",
            ]
        ),
        encoding="utf-8",
    )
    idx = build_wd_tag_index(tags_csv)
    vt_names = {idx.names[i] for i in idx.vt_char_indices}
    non_vt_names = {idx.names[i] for i in idx.non_vt_char_indices}
    assert "uruha_rushia" in vt_names
    assert "bubba_(watson_amelia)" not in vt_names and "bubba_(watson_amelia)" not in non_vt_names
    assert "subaru_duck" not in vt_names and "subaru_duck" not in non_vt_names
    assert "asuna_(blue_archive)" in non_vt_names
    assert idx.photorealistic_idx >= 0


def test_crop_video_canvas_blank_guard_and_corrupt_image_fail_closed(tmp_path: Path) -> None:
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

    # Corrupt PNG file and empty ndarray fail closed cleanly (Medium #4)
    bad_png = tmp_path / "corrupt.png"
    bad_png.write_bytes(b"not a real png payload")
    assert to_pil_rgb(bad_png) is None
    assert to_pil_rgb(np.zeros((0, 0, 3), dtype=np.uint8)) is None


# ---------------------------------------------------------------------------
# Stage-2 WD-Tagger scoring & all precision-first safety vetoes
# ---------------------------------------------------------------------------


def test_wd_scoring_accepts_clear_vtuber_and_enforces_all_vetoes() -> None:
    idx = _synthetic_wd_index()

    # Clean Shirakami Fubuki hit (holosolus style)
    p = np.zeros(len(idx.names), dtype=np.float32)
    p[idx.vt_idx] = 0.97
    p[6] = 0.99  # 1girl
    p[8] = 0.96  # shirakami_fubuki
    matched, sc, tag, veto = score_wd_probabilities(p, idx)
    assert matched is True and sc >= 0.96 and tag in {"virtual_youtuber", "shirakami_fubuki"} and veto == ""

    # Veto 1: cosplay >= 0.40
    p_cos = p.copy()
    p_cos[idx.cosplay_idx] = 0.68
    m, sc, _, veto = score_wd_probabilities(p_cos, idx)
    assert m is False and sc == 0.0 and veto.startswith("cosplay:")

    # Veto 2a: realistic >= 0.35
    p_real = p.copy()
    p_real[idx.realistic_idx] = 0.58
    m, sc, _, veto = score_wd_probabilities(p_real, idx)
    assert m is False and sc == 0.0 and veto.startswith("realistic:")

    # Veto 2b: photorealistic >= 0.35 (Medium #1)
    p_photo = p.copy()
    p_photo[idx.photorealistic_idx] = 0.42
    m, sc, _, veto = score_wd_probabilities(p_photo, idx)
    assert m is False and sc == 0.0 and veto.startswith("photorealistic:")

    # Veto 3: no_humans >= 0.45
    p_chiikawa = np.zeros(len(idx.names), dtype=np.float32)
    p_chiikawa[idx.vt_idx] = 0.60
    p_chiikawa[idx.no_humans_idx] = 0.56
    m, sc, _, veto = score_wd_probabilities(p_chiikawa, idx)
    assert m is False and sc == 0.0 and veto.startswith("no_humans:")

    # Veto 4: non-VTuber anime franchises (Genshin, Blue Archive, Fate, Precure)
    for char_pos, expected_name in (
        (10, "hu_tao_(genshin_impact)"),
        (11, "hoshina_hikaru"),
        (12, "asuna_(blue_archive)"),
        (13, "artoria_pendragon_(fate)"),
    ):
        p_non_vt = np.zeros(len(idx.names), dtype=np.float32)
        p_non_vt[idx.vt_idx] = 0.65
        p_non_vt[6] = 0.95  # 1girl
        p_non_vt[char_pos] = 0.92
        m, sc, _, veto = score_wd_probabilities(p_non_vt, idx)
        assert m is False and sc == 0.0 and veto.startswith(f"non_vtuber_char:{expected_name}:")

    # Veto 5: missing humanoid avatar subject without strong VTuber character match
    p_nosubj = np.zeros(len(idx.names), dtype=np.float32)
    p_nosubj[idx.vt_idx] = 0.62
    p_nosubj[6] = 0.08  # 1girl too low
    m, sc, _, veto = score_wd_probabilities(p_nosubj, idx)
    assert m is False and sc == 0.0 and veto.startswith("no_avatar_subject:")

    # Strong humanoid VTuber character override passes even if 1girl is low
    p_override = p_nosubj.copy()
    p_override[9] = 0.88  # roboco-san
    m, sc, tag, veto = score_wd_probabilities(p_override, idx)
    assert m is True and sc == pytest.approx(0.88, abs=1e-4) and tag == "roboco-san" and veto == ""


def test_classifier_stage1_reject_classify_frames_ranking_and_fail_closed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ROBOTAPP_ML_NICHE", "0")
    # Missing weights fail closed with zero exception
    clf_missing = LocalImageNicheClassifier(model_dir=tmp_path / "empty_models")
    assert clf_missing.is_ready() is False
    res_missing = clf_missing.classify_frame(_rich_image(), brand="vtubers")
    assert res_missing.matched is False and res_missing.stage == "unavailable"

    # <= 100-byte stub files fail closed consistently (Medium #4)
    stub_dir = tmp_path / "stub_models"
    stub_dir.mkdir()
    for name in ("clip_vision_int8.onnx", "wd_vit_v3.onnx", "wd_vit_v3_tags.csv"):
        (stub_dir / name).write_bytes(b"tiny")
    clf_stub = LocalImageNicheClassifier(model_dir=stub_dir)
    assert clf_stub.is_ready() is False
    assert clf_stub.classify_frame(_rich_image(), brand="vtubers").stage == "unavailable"

    # Missing onnxruntime makes is_ready() False BEFORE live ADB capture (Medium #4)
    monkeypatch.setattr(niche_image, "_onnxruntime_available", lambda: False)
    clf_no_ort = LocalImageNicheClassifier(model_dir=tmp_path)
    assert clf_no_ort.is_ready() is False
    screen_no_cap = _LiveScreenStub(_rich_image((1080, 2460)))
    res_no_ort = check_live_screen_niche(screen_no_cap, brand="vtubers", classifier=clf_no_ort)
    assert res_no_ort.stage == "unavailable" and screen_no_cap.capture_calls == 0
    monkeypatch.setattr(niche_image, "_onnxruntime_available", lambda: True)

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
    clf._run_stage1_clip_margin = lambda _im: -0.05  # type: ignore[method-assign]
    res = clf.classify_frame(_rich_image(), brand="vtubers")
    assert res.matched is False and res.stage == "stage1_clip_reject"
    assert stage2_calls == 0

    # Dead-code fix: in classify_frames(), stage1_clip_reject (-0.05) MUST beat blank (0.0)
    blank = Image.new("RGB", (160, 160), (0, 0, 0))
    res_blank_vs_reject = clf.classify_frames([blank, _rich_image()], brand="vtubers")
    assert res_blank_vs_reject.matched is False
    assert res_blank_vs_reject.stage == "stage1_clip_reject"
    assert res_blank_vs_reject.frames_checked == 2

    # Multi-frame early-exits on first match
    margins = iter([-0.01, 0.065, 0.080])
    idx = _synthetic_wd_index()
    p_hit = np.zeros(len(idx.names), dtype=np.float32)
    p_hit[idx.vt_idx] = 0.97
    p_hit[6] = 0.99
    p_hit[8] = 0.96
    clf._wd_index = idx
    clf._run_stage1_clip_margin = lambda _im: next(margins)  # type: ignore[method-assign]
    clf._run_stage2_wd_probs = lambda _im: p_hit  # type: ignore[method-assign]

    res_multi = clf.classify_frames([_rich_image(), _rich_image(), _rich_image()], brand="vtubers")
    assert res_multi.matched is True
    assert res_multi.frames_checked == 2
    assert res_multi.reason.startswith("image:")


def test_corrupt_onnx_weights_fail_closed_and_block_repeat_adb_captures(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ROBOTAPP_ML_NICHE", "0")
    corrupt_dir = tmp_path / "corrupt"
    corrupt_dir.mkdir()
    for name in ("clip_vision_int8.onnx", "wd_vit_v3.onnx", "wd_vit_v3_tags.csv"):
        (corrupt_dir / name).write_bytes(b"X" * 512)

    clf = LocalImageNicheClassifier(model_dir=corrupt_dir)
    assert clf.is_ready() is True  # Files exist before first load attempt
    res1 = clf.classify_frame(_rich_image(), brand="vtubers")
    assert res1.matched is False and res1.stage == "unavailable"
    # After corrupt load failure, is_ready() flips False so live runs never waste ADB screencaps
    assert clf.is_ready() is False

    screen = _LiveScreenStub(_rich_image((1080, 2460)))
    res2 = check_live_screen_niche(screen, brand="vtubers", classifier=clf)
    assert res2.stage == "unavailable" and screen.capture_calls == 0

    clf.close()
    assert clf._load_failed is False and clf._stage1 is None and clf._stage2 is None


def test_thread_safe_stage_init_and_singleton_unload(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Verify concurrent _ensure_stage1 calls publish atomic _Stage1State without racing companion fields
    model_dir = tmp_path / "m"
    model_dir.mkdir()
    (model_dir / "clip_vision_int8.onnx").write_bytes(b"0" * 512)
    (model_dir / "wd_vit_v3.onnx").write_bytes(b"0" * 512)
    (model_dir / "wd_vit_v3_tags.csv").write_bytes(b"0" * 512)
    prompts = tmp_path / "prompts.npz"
    np.savez(prompts, pos_embeds=np.ones((2, 512), dtype=np.float32), neg_embeds=np.zeros((2, 512), dtype=np.float32))

    init_count = 0

    class _FakeSess:
        def __init__(self, *_a, **_kw) -> None:
            nonlocal init_count
            time.sleep(0.02)
            init_count += 1

        def get_inputs(self):
            return [SimpleNamespace(name="pixel_values", shape=[1, 3, 224, 224])]

        def run(self, _out, _feed):
            return [np.ones((1, 512), dtype=np.float32)]

    fake_ort = SimpleNamespace(
        SessionOptions=lambda: SimpleNamespace(intra_op_num_threads=1, inter_op_num_threads=1),
        InferenceSession=_FakeSess,
    )
    import sys

    monkeypatch.setitem(sys.modules, "onnxruntime", fake_ort)
    monkeypatch.setattr(niche_image, "_onnxruntime_available", lambda: True)

    clf = LocalImageNicheClassifier(model_dir=model_dir, prompts_path=prompts)
    errors: list[Exception] = []

    def _worker() -> None:
        try:
            assert clf._ensure_stage1() is True
            assert clf._stage1 is not None
            assert clf._stage1.input_name == "pixel_values"
            assert clf._stage1.pos_embeds.shape == (2, 512)
            _ = clf._run_stage1_clip_margin(_rich_image())
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=_worker) for _ in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    assert init_count == 1
    clf.close()
    assert clf._stage1 is None and clf._clip_sess is None

    # Singleton unload releases cleanly
    s1 = get_image_classifier()
    unload_image_classifier()
    s2 = get_image_classifier()
    assert s1 is not s2
    unload_image_classifier()


def test_download_models_uses_pinned_revisions_verifies_sha256_and_cleans_part(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Every default MODEL_SPEC must have an immutable 40-char git revision and 64-char SHA-256
    for spec in MODEL_SPECS:
        assert len(spec.revision) == 40 and spec.revision != "main"
        assert len(spec.sha256) == 64

    payload = b"verified-onnx-payload-" * 20
    good_sha = hashlib.sha256(payload).hexdigest()
    seen_urls: list[str] = []

    class _FakeResp:
        def __init__(self, body: bytes) -> None:
            self._body = body

        def __enter__(self):
            return self

        def __exit__(self, *_a):
            return False

        def raise_for_status(self) -> None:
            return None

        def iter_content(self, chunk_size: int = 1024):
            yield self._body

    import requests

    def _fake_get(url: str, **_kw):
        seen_urls.append(url)
        return _FakeResp(payload)

    monkeypatch.setattr(requests, "get", _fake_get)
    monkeypatch.setattr(
        niche_image,
        "MODEL_SPECS",
        (ModelSpec("org/repo", "a" * 40, "model.onnx", "test.onnx", good_sha),),
    )

    out = download_models(tmp_path)
    assert out["test.onnx"].read_bytes() == payload
    assert seen_urls == [f"https://huggingface.co/org/repo/resolve/{'a' * 40}/model.onnx"]
    assert not (tmp_path / "test.onnx.part").exists()

    # SHA-256 mismatch fails closed and deletes .part file
    bad_dir = tmp_path / "bad_hash"
    monkeypatch.setattr(
        niche_image,
        "MODEL_SPECS",
        (ModelSpec("org/repo", "b" * 40, "model.onnx", "bad.onnx", "0" * 64),),
    )
    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        download_models(bad_dir)
    assert not (bad_dir / "bad.onnx").exists()
    assert not (bad_dir / "bad.onnx.part").exists()


# ---------------------------------------------------------------------------
# C-N6: WindowGuard, bounded ADB timeout, ChallengeActivity, fore_app, user, stale expand
# ---------------------------------------------------------------------------


def test_capture_screen_frame_enforces_window_guard_timeout_and_never_uses_raw_adb(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import robotapp.vision_screen as vs

    def _boom_adb(*_a, **_kw):
        raise AssertionError("capture_screen_frame_rgb must NEVER call raw capture_frame_adb")

    monkeypatch.setattr(vs, "capture_frame_adb", _boom_adb)

    # 1. Missing WindowGuard & verify() fails closed with OutsideWindow
    unguarded_phone = _GuardedPhoneStub(guard=None)
    unguarded_screen = SimpleNamespace(phone=unguarded_phone)
    with pytest.raises(OutsideWindow):
        capture_screen_frame_rgb(unguarded_screen, platform="instagram", expected_user=11)

    # 2. Guarded phone uses bounded timeout <= 8s (clamped by deadline), never 60s default
    guard = fake_guard()
    phone = _GuardedPhoneStub(guard=guard)
    screen = SimpleNamespace(phone=phone, guard=guard)
    now_dt = datetime(2026, 12, 16, 12, 0, 0, tzinfo=WIB)
    img = capture_screen_frame_rgb(
        screen,
        platform="instagram",
        expected_user=11,
        deadline=now_dt + timedelta(seconds=5),
        now=lambda: now_dt,
    )
    assert img is not None
    assert phone.screencap_timeouts == [4]  # min(8, int(5 - 1))

    # 3. Exhausted deadline (< 2s left) skips capture cleanly without calling ADB
    img_expired = capture_screen_frame_rgb(
        screen,
        platform="instagram",
        expected_user=11,
        deadline=now_dt + timedelta(seconds=1.5),
        now=lambda: now_dt,
    )
    assert img_expired is None
    assert len(phone.screencap_timeouts) == 1

    # 4. Empty screencap_bytes returns None (never falls back to capture_frame_adb)
    empty_phone = _GuardedPhoneStub(guard=guard, blob=b"")
    assert capture_screen_frame_rgb(SimpleNamespace(phone=empty_phone, guard=guard), platform="instagram", expected_user=11) is None


def test_capture_screen_frame_blocks_challenge_login_wrong_app_wrong_user_and_systemui() -> None:
    guard = fake_guard()

    # ChallengeActivity in focused_window -> NonRecoverableStop BEFORE screencap
    p_chal = _GuardedPhoneStub(
        guard=guard,
        focus="mCurrentFocus=Window{1 u11 com.instagram.android/com.instagram.challenge.ChallengeActivity}",
    )
    with pytest.raises(NonRecoverableStop):
        capture_screen_frame_rgb(SimpleNamespace(phone=p_chal, guard=guard), platform="instagram", expected_user=11)
    assert p_chal.screencap_timeouts == []

    # LoginActivity / Keyguard in focused_window -> returns None BEFORE screencap
    p_login = _GuardedPhoneStub(
        guard=guard,
        focus="mCurrentFocus=Window{1 u11 com.instagram.android/com.instagram.login.LoginActivity}",
    )
    assert capture_screen_frame_rgb(SimpleNamespace(phone=p_login, guard=guard), platform="instagram", expected_user=11) is None
    assert p_login.screencap_timeouts == []

    # Wrong foreground app (Launcher) -> returns None BEFORE screencap
    p_launcher = _GuardedPhoneStub(guard=guard, fore=("com.transsion.XOSLauncher", 11))
    assert capture_screen_frame_rgb(SimpleNamespace(phone=p_launcher, guard=guard), platform="instagram", expected_user=11) is None
    assert p_launcher.screencap_timeouts == []

    # Wrong Android user (User 0 when expecting User 11) -> SessionCutoff("user_guard") BEFORE screencap
    p_u0 = _GuardedPhoneStub(guard=guard, user=0, fore=(IG_PKG, 0))
    with pytest.raises(SessionCutoff) as exc_info:
        capture_screen_frame_rgb(SimpleNamespace(phone=p_u0, guard=guard), platform="instagram", expected_user=11)
    assert exc_info.value.reason_code == "user_guard"
    assert p_u0.screencap_timeouts == []

    # SystemUI overlay in raw_elements -> returns None BEFORE screencap
    p_ok = _GuardedPhoneStub(guard=guard)
    sysui_els = [Element(resource_id="com.android.systemui:id/dialog", text="USB debugging", bounds=(0, 0, 1080, 500))]
    assert (
        capture_screen_frame_rgb(
            SimpleNamespace(phone=p_ok, guard=guard),
            platform="instagram",
            expected_user=11,
            raw_elements=sysui_els,
        )
        is None
    )
    assert p_ok.screencap_timeouts == []

    # Modal CAPTCHA on :id/title in raw_elements -> NonRecoverableStop BEFORE screencap
    captcha_els = [
        Element(resource_id=f"{TT_PKG}:id/title", text="Slide to verify", bounds=(100, 600, 900, 700)),
    ]
    with pytest.raises(NonRecoverableStop):
        capture_screen_frame_rgb(
            SimpleNamespace(phone=p_ok, guard=guard),
            platform="tiktok",
            expected_user=11,
            raw_elements=captcha_els,
        )
    assert p_ok.screencap_timeouts == []


def test_capture_screen_frame_reuses_fresh_ocr_frame_on_u2_and_vision_screen() -> None:
    guard = fake_guard()
    phone = _GuardedPhoneStub(guard=guard)
    bgr = np.asarray(_rich_image((160, 160)), dtype=np.uint8)[:, :, ::-1]

    # U2Screen fresh cached OCR frame with matching last_xml -> 0 screencap_bytes calls
    u2_screen = U2Screen.__new__(U2Screen)
    u2_screen.guard = guard
    u2_screen.phone = phone
    u2_screen.last_xml = "<hierarchy id='1'/>"
    u2_screen.last_frame = bgr
    u2_screen._last_frame_ts = time.monotonic()
    u2_screen._last_frame_xml = "<hierarchy id='1'/>"
    got = capture_screen_frame_rgb(
        u2_screen,
        platform="instagram",
        expected_user=11,
        reuse_cached_frame=True,
    )
    assert got is not None and phone.screencap_timeouts == []

    # If last_xml changed after a tap/read, cached frame is ignored -> fresh screencap_bytes
    u2_screen.last_xml = "<hierarchy id='2'/>"
    got_fresh = capture_screen_frame_rgb(
        u2_screen,
        platform="instagram",
        expected_user=11,
        reuse_cached_frame=True,
    )
    assert got_fresh is not None and len(phone.screencap_timeouts) == 1

    # VisionScreen with fresh _ocr_cache_ts and non-None _ocr_cache_dhash -> 0 capture_frame calls
    vis = SimpleNamespace(
        guard=guard,
        phone=phone,
        last_frame=bgr,
        _ocr_cache_ts=time.monotonic(),
        _ocr_cache_dhash=12345,
        capture_frame=lambda: (_ for _ in ()).throw(AssertionError("should reuse fresh VisionScreen frame")),
    )
    got_vis = capture_screen_frame_rgb(vis, platform="instagram", expected_user=11)
    assert got_vis is not None


def test_replay_screen_detection_covers_fake_warmup_audited_and_fake_phone() -> None:
    class FakeWarmupScreen:
        pass

    class AuditedLegacyScreen:
        pass

    assert niche_image._is_replay_screen(FakeWarmupScreen()) is True
    assert niche_image._is_replay_screen(AuditedLegacyScreen()) is True
    assert niche_image._is_replay_screen(SimpleNamespace(phone=FakePhone())) is True


# ---------------------------------------------------------------------------
# feed_enrich.py, first_post.py, organic_feed.py, platform loops, and WatchEvidence
# ---------------------------------------------------------------------------


def test_feed_enrich_refreshes_post_expand_elements_before_step4_image_check(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """C-N6 regression: after Step 2 expands/collapses a caption, Step 4 MUST NOT trust stale pre_expand_els."""
    monkeypatch.setenv(IMAGE_CHECK_ENV, "1")

    initial_els = [
        Element(
            resource_id=f"{IG_PKG}:id/clips_viewer_container",
            desc="Reel by mysteryclipper. Double tap to play or pause.",
            bounds=(0, 0, 1080, 2150),
        ),
        Element(resource_id=f"{IG_PKG}:id/clips_video_container", bounds=(0, 0, 1080, 2150)),
        Element(resource_id=f"{IG_PKG}:id/clips_author_username", text="mysteryclipper", bounds=(48, 1780, 440, 1840)),
        Element(
            resource_id=f"{IG_PKG}:id/clips_caption_component",
            text="",
            bounds=(48, 1880, 860, 1950),
            clickable=False,
        ),
        Element(
            resource_id=f"{IG_PKG}:id/clips_caption_text",
            text="funny clip…",
            bounds=(48, 1880, 860, 1950),
            clickable=True,
        ),
    ]
    expanded_els = [
        *initial_els[:-2],
        Element(
            resource_id=f"{IG_PKG}:id/clips_caption_component",
            text="",
            bounds=(48, 1600, 860, 1950),
            clickable=False,
        ),
        Element(
            resource_id=f"{IG_PKG}:id/clips_caption_text",
            text="funny clip from last night stream still no keyword",
            bounds=(48, 1600, 860, 1950),
            clickable=True,
        ),
    ]
    # Suppose collapse accidentally landed on a modal CAPTCHA screen!
    captcha_post_collapse = [
        Element(resource_id=f"{IG_PKG}:id/title", text="Confirm you're human", bounds=(80, 700, 1000, 820)),
    ]

    class _MutatingScreen(_LiveScreenStub):
        def __init__(self) -> None:
            super().__init__(_rich_image((1080, 2460)))
            self._reads = iter([expanded_els, captcha_post_collapse])
            self.taps: list[tuple[int, int]] = []

        def elements(self, force_ocr: bool = False):
            return next(self._reads, captcha_post_collapse)

        def tap_xy(self, x: int, y: int) -> None:
            self.taps.append((x, y))

    scr = _MutatingScreen()
    stub = _StubClassifier(ImageCheckResult(matched=True, reason="image:virtual_youtuber:0.95", frames_checked=1))
    res = feed_enrich.enrich_feed_niche(
        "instagram",
        scr,
        initial_els,
        brand="vtubers",
        creator="mysteryclipper",
        caption="funny clip…",
        sleep=lambda _s: None,
        allow_tap_expand=True,
        allow_ocr=False,
        image_classifier=stub,
    )
    # Step 2 really tapped to expand, and Step 4 refreshed and saw captcha_post_collapse -> NEVER captured!
    assert len(scr.taps) >= 1
    assert scr.capture_calls == 0
    assert stub.calls == []
    assert res.reason == ""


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

    # Never runs when time budget is under minimum floor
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


def test_captionless_image_rescued_clips_survive_first_post_and_sample_probe_feed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Medium #3 regression: captionless clips rescued by local_image must NOT be dropped."""
    monkeypatch.setenv(IMAGE_CHECK_ENV, "1")
    els = _ig_player_elements("holosolus", caption="")
    nav_els = [
        Element(desc="Reels", text="Reels", bounds=(420, 2250, 620, 2400), clickable=True),
    ]

    # Fake enrich_feed_niche returning a captionless local_image rescue
    def _fake_enrich(_plat, _scr, elements, **_kw):
        return feed_enrich.EnrichedFeedResult(
            elements=elements,
            creator="holosolus",
            caption="",
            signals=feed_enrich.extract_niche_signals("instagram", elements, creator="holosolus", caption=""),
            reason="image:shirakami_fubuki:0.97",
            source="local_image",
            image_used=True,
        )

    monkeypatch.setattr(first_post, "enrich_feed_niche", _fake_enrich)
    monkeypatch.setattr(nichebench, "enrich_feed_niche", _fake_enrich)

    # 1. first_post.PhoneGateReader.feed() keeps the captionless image-rescued clip
    reads = iter([nav_els, els, []])

    class _Scr:
        def size(self):
            return (1080, 2460)

        def elements(self):
            return next(reads, [])

    driver = SimpleNamespace(
        check_environment=lambda *_a: None,
        safe_tap=lambda _el: True,
        pause=lambda _s: None,
        sleep=lambda _s: None,
        swipe_next_feed_item=lambda: None,
        brand_ref=lambda: "vtubers",
        wall_clock=lambda: datetime(2026, 12, 16, 12, 0, 0, tzinfo=WIB),
        _learned_handles=set(),
        app_package=IG_PKG,
    )
    worker = SimpleNamespace(
        driver=driver,
        screen=_Scr(),
        phone=object.__new__(AdbPhone),
        spec=SimpleNamespace(platform="instagram", user=11, test_mode=False, niche_keywords=set(), must_finish_by=None),
        poster=SimpleNamespace(_back_to_feed=lambda: None),
        _extract_meta=lambda _e: ("holosolus", ""),
    )
    gate = first_post.PhoneGateReader(worker)
    sampled = gate.feed()
    assert len(sampled) == 1
    assert sampled[0]["creator"] == "holosolus"
    assert sampled[0]["image_reason"] == "image:shirakami_fubuki:0.97"

    # 2. nichebench.sample_probe_feed() keeps the captionless image-rescued clip and scores it as niche
    reads2 = iter([nav_els, els])
    worker2 = SimpleNamespace(
        driver=driver,
        screen=SimpleNamespace(size=lambda: (1080, 2460), elements=lambda: next(reads2, [])),
        phone=object.__new__(AdbPhone),
        spec=SimpleNamespace(platform="instagram", user=11, test_mode=False, niche_keywords=set(), must_finish_by=None),
        poster=SimpleNamespace(_back_to_feed=lambda: None),
    )
    res = nichebench.CaseResult("test_img", "instagram", "feed")
    nichebench.sample_probe_feed(worker2, res, limit=1, require_organic_surface=False)
    assert res.feed_total == 1 and res.feed_hits == 1
    assert res.checkpoints["feed_items"][0]["image_reason"] == "image:shirakami_fubuki:0.97"


def test_organic_feed_and_platform_post_watch_preserve_image_reason(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """H-N3 #1 regression: post-watch checks & organic_feed MUST preserve image_reason when same_creator."""
    from robotapp.warmup.instagram import InstagramWarmup
    from robotapp.warmup.tiktok import TikTokWarmup
    from robotapp.warmup.youtube import YouTubeWarmup

    # 1. OrganicFeedCollector credits image_reason items (including captionless)
    spec_org = WarmupSpec(
        job_id="job-org",
        brand="vtubers",
        brand_id=organic_feed.VTUBERS_BRAND_ID,
        user=11,
        proxy_id="",
        profile_id="prof-vt",
        platform="instagram",
        day_index=1,
        targets={"watch_time_s": 60},
        niche_keywords={"vtuber"},
        test_mode=False,
    )
    collector = organic_feed.OrganicFeedCollector(spec_org, organic_feed.VTUBERS_BRAND_ID)
    ig_els = [
        *_ig_player_elements("holosolus", "we just gotta lock in"),
        Element(desc="Reels", text="Reels", bounds=(420, 2250, 620, 2400), selected=True),
    ]
    assert collector.observe(ig_els, creator="holosolus", caption="we just gotta lock in", image_reason="image:shirakami_fubuki:0.97") is True
    assert collector.total == 1 and collector.hits == 1

    # 2. Verify all 3 platform feed loops preserve image_reason post-watch (engage + TikTok FYP gate)
    for platform, cls, els_fn in (
        ("instagram", InstagramWarmup, lambda: _ig_player_elements("holosolus", "we just gotta lock in")),
        ("tiktok", TikTokWarmup, lambda: _tt_player_elements("mysteryclipper", "no way lol")),
        ("youtube", YouTubeWarmup, lambda: _yt_shorts_elements("@mysteryclipper", "no way lol")),
    ):
        spec = WarmupSpec(
            job_id=f"job-{platform}-img",
            brand="vtubers",
            brand_id=organic_feed.VTUBERS_BRAND_ID,
            user=11,
            proxy_id="",
            profile_id="prof-vt",
            platform=platform,
            day_index=1,
            targets={"watch_time_s": 5, "likes": 1},
            niche_keywords={"vtuber", "hololive"},
            engage_after_s=0,
            test_mode=True,
        )
        els = els_fn()
        screen = SimpleNamespace(
            size=lambda: (1080, 2460),
            elements=lambda force_ocr=False: els,
            press_back=lambda: None,
        )
        driver = WarmupSessionDriver(spec, FakePhone(), screen, emit=lambda _ev: None, sleep=lambda _s: None)
        driver.check_environment = lambda *_a, **_kw: None  # type: ignore[method-assign]
        driver.swipe_next_feed_item = lambda: None  # type: ignore[method-assign]
        driver.maybe_scroll_back = lambda: False  # type: ignore[method-assign]

        def _fake_watch(secs: float, _d=driver) -> float:
            _d.watch_s += max(float(secs), 6.0)
            return float(secs)

        driver.watch_slice_loop = _fake_watch  # type: ignore[method-assign]

        engaged_calls: list[str] = []
        worker = object.__new__(cls)
        worker.spec = spec
        worker.phone = FakePhone()
        worker.screen = screen
        worker.driver = driver
        worker._seeded = False

        # Stub platform-specific helpers to isolate the post-watch image_reason preservation
        if platform == "instagram":
            worker._action_blocked = lambda _e: False
            worker._extract_meta = lambda _e: ("holosolus", "we just gotta lock in")
            worker._maybe_engage = lambda _e, tid, *_a: engaged_calls.append(tid)
            worker._non_niche_watch_left = lambda: 60.0
            worker._is_nsf2_long_session = lambda: False
            mod_name = "robotapp.warmup.instagram"
            run_loop = lambda: worker._reels_loop()
        elif platform == "tiktok":
            worker._on_foryou = lambda _e: True
            worker._extract_meta = lambda _e: ("mysteryclipper", "no way lol")
            worker._tiktok_live_kind = lambda _e: ""
            worker._is_ad_or_live = lambda _e: False
            worker._maybe_engage = lambda _e, tid, *_a: engaged_calls.append(tid)
            worker._is_long_session = lambda: False
            mod_name = "robotapp.warmup.tiktok"
            run_loop = lambda: worker._feed_loop()
        else:
            worker._open_shorts_tab = lambda: True
            worker._wait_shorts_ready = lambda e: e
            worker._extract_shorts_meta_with_ocr = lambda _e: ("@mysteryclipper", "no way lol")
            worker._own_handles = lambda: set()
            worker._is_nsf2_long_session = lambda: False
            worker._maybe_engage_shorts = lambda _e, tid, *_a: engaged_calls.append(tid)
            mod_name = "robotapp.warmup.youtube"
            run_loop = lambda: worker._shorts_loop(5.0)

        import importlib

        mod = importlib.import_module(mod_name)
        monkeypatch.setattr(
            mod,
            "enrich_feed_niche",
            lambda plat, _scr, elements, *, creator="", caption="", **_kw: feed_enrich.EnrichedFeedResult(
                elements=elements,
                creator=creator,
                caption=caption,
                signals=feed_enrich.extract_niche_signals(plat, elements, creator=creator, caption=caption),
                reason="image:shirakami_fubuki:0.97",
                source="local_image",
                image_used=True,
            ),
        )
        run_loop()
        assert len(engaged_calls) == 1, f"{platform} dropped post-watch image_reason before _maybe_engage"
        if platform == "tiktok":
            assert driver.fyp_niche_ratio == 1.0, "TikTok FYP gate dropped image-matched clip"


def test_driver_clip_kind_learned_creators_isolation_and_watch_evidence(tmp_path: Path) -> None:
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

    assert driver.clip_kind("holosolus we just gotta lock in", creator="holosolus") == "off"
    assert (
        driver.clip_kind(
            "holosolus we just gotta lock in",
            creator="holosolus",
            image_reason="image:shirakami_fubuki:0.97",
        )
        == "niche"
    )
    item = driver.begin_item("niche", image_reason="image:shirakami_fubuki:0.97")
    assert item["image_reason"] == "image:shirakami_fubuki:0.97"

    # Image-only clips MUST NEVER auto-promote into learned_creators.json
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


def test_search_stream_watch_item_guards_and_watch_evidence_credit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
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
        own_handles={"horalixscripts8"},
        account_handle="horalixscripts8",
        test_mode=False,
    )
    live_phone = object.__new__(AdbPhone)
    screen = _LiveScreenStub(_rich_image((1080, 2460)))
    driver = WarmupSessionDriver(spec, live_phone, screen, emit=lambda _ev: None, sleep=lambda _s: None)
    seen_items: list[dict] = []

    def _rec_watch(seconds: float) -> float:
        if driver.item is not None:
            seen_items.append(dict(driver.item))
        return float(seconds)

    driver.watch_slice_loop = _rec_watch  # type: ignore[method-assign]
    els = _ig_player_elements("holosolus", "we just gotta lock in…")

    # 1. Default OFF: off-niche
    monkeypatch.delenv(IMAGE_CHECK_ENV, raising=False)
    kind_off, _ = search_stream._watch_item(
        driver, els, "holosolus", "we just gotta lock in…", watch_left=30.0,
        metadata=lambda _e: ("holosolus", "we just gotta lock in…"), like_button=lambda _e: None,
    )
    assert kind_off == "off"

    # 2. Guard checks when enabled: tight watch_left (< 10s), ad, own account skip image check (H-N3 #3)
    monkeypatch.setenv(IMAGE_CHECK_ENV, "1")
    check_calls: list[dict] = []

    def _mock_check(_scr, **kw):
        check_calls.append(kw)
        return ImageCheckResult(
            matched=True, reason="image:shirakami_fubuki:0.97", stage="stage2_wd_hit", wd_score=0.97, frames_checked=1
        )

    monkeypatch.setattr(niche_image, "check_live_screen_niche", _mock_check)

    # Tight deadline floor (< 10s): skips image check
    kind_tight, _ = search_stream._watch_item(
        driver, els, "holosolus", "we just gotta lock in…", watch_left=5.0,
        metadata=lambda _e: ("holosolus", "we just gotta lock in…"), like_button=lambda _e: None,
    )
    assert kind_tight == "off" and check_calls == []

    # Sponsored ad: skips image check
    ad_els = [*els, Element(text="Sponsored", bounds=(48, 1700, 240, 1740))]
    search_stream._watch_item(
        driver, ad_els, "holosolus", "we just gotta lock in…", watch_left=30.0,
        metadata=lambda _e: ("holosolus", "we just gotta lock in…"), like_button=lambda _e: None,
    )
    assert check_calls == []

    # Own account: skips image check
    search_stream._watch_item(
        driver, _ig_player_elements("horalixscripts8", "test"), "horalixscripts8", "test", watch_left=30.0,
        metadata=lambda _e: ("horalixscripts8", "test"), like_button=lambda _e: None,
    )
    assert check_calls == []

    # Valid player with budget >= 10s: matches and stores image_reason on driver.item for WatchEvidence
    seen_items.clear()
    kind_on, _ = search_stream._watch_item(
        driver, els, "holosolus", "we just gotta lock in…", watch_left=120.0,
        metadata=lambda _e: ("holosolus", "we just gotta lock in…"), like_button=lambda _e: None,
    )
    assert kind_on == "niche"
    assert len(check_calls) == 1
    assert check_calls[0]["platform"] == "instagram" and check_calls[0]["expected_user"] == 11
    assert seen_items[-1]["image_reason"] == "image:shirakami_fubuki:0.97"

    # 3. Fatal safety stop propagates out of search_stream._watch_item
    def _raise_stop(_scr, **_kw):
        raise OutsideWindow("outside warmup window")

    monkeypatch.setattr(niche_image, "check_live_screen_niche", _raise_stop)
    with pytest.raises(OutsideWindow):
        search_stream._watch_item(
            driver, els, "holosolus", "we just gotta lock in…", watch_left=30.0,
            metadata=lambda _e: ("holosolus", "we just gotta lock in…"), like_button=lambda _e: None,
        )


def test_watch_evidence_credits_image_matched_search_stream_without_breaking_seed_audit() -> None:
    """H-N3 #2 regression: WatchEvidence credits search_stream image hits while keeping seed_watch text-backed."""
    from robotapp.warmup.playback_proof import PlaybackProofVerdict

    spec = WarmupSpec(
        job_id="job-we-img",
        brand="vtubers",
        brand_id="a3fbbea9b9fb493bb1473577aa94ad95",
        user=11,
        proxy_id="",
        profile_id="prof-vt",
        platform="instagram",
        day_index=1,
        targets={"watch_time_s": 60},
        niche_keywords={"vtuber"},
        search_stream=True,
        test_mode=False,
    )
    els = _ig_player_elements("holosolus", "we just gotta lock in")
    screen = SimpleNamespace(size=lambda: (1080, 2460), elements=lambda: els, current=els)
    driver = WarmupSessionDriver(spec, FakePhone(), screen, emit=lambda _ev: None, sleep=lambda _s: None)
    driver.watch_slice_loop = lambda s: float(s)  # type: ignore[method-assign]
    worker = SimpleNamespace(spec=spec, driver=driver, screen=screen)

    verdict = PlaybackProofVerdict(
        verified=True,
        reason="verified_motion_and_identity",
        app="instagram",
        long_form=False,
        start_identity=("holosolus", "we just gotta lock in"),
        middle_identity=("holosolus", "we just gotta lock in"),
        end_identity=("holosolus", "we just gotta lock in"),
        identity_stable=True,
        frames_captured=3,
    )
    observer = SimpleNamespace(
        observe_watch=lambda _drv, watch_fn, secs, *, start_state, read_end_state, **_kw: (
            watch_fn(secs),
            verdict,
            read_end_state(),
        )
    )
    watch = nichebench.WatchEvidence(worker, require_playback_proof=True, proof_observer=observer)
    driver.emit({"t": "search", "query": "vtuber", "ok": True})
    driver.begin_item("niche", image_reason="image:shirakami_fubuki:0.97")
    driver.watch_slice_loop(10.0)
    driver.emit({"t": "search_stream_item", "app": "instagram", "kind": "niche", "full_watch": True})

    assert len(watch._verified_stream_ids) == 1
    assert watch.playback_evidence[-1]["niche_hit"] is True
    assert watch.playback_evidence[-1]["image_reason"] == "image:shirakami_fubuki:0.97"
    watch_events = [e for e in watch.metric_events if e.get("kind") == "watch"]
    assert watch_events[-1]["is_niche"] is True and watch_events[-1]["full_watch"] is True


# ---------------------------------------------------------------------------
# Cycle 10 regressions: H-C10-3..6, H-N3 #2, M-C10-3..5, and LOW notes
# ---------------------------------------------------------------------------


def test_h_c10_3_batched_adb_guard_and_bounded_vision_screen_capture(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """H-C10-3: AdbPhone guard queries batch into 1 bounded shell call; VisionScreen never calls 45-90s capture_frame_adb."""
    import robotapp.vision_screen as vs

    def _boom_adb(*_a, **_kw):
        raise AssertionError("must NEVER call unbounded capture_frame_adb")

    monkeypatch.setattr(vs, "capture_frame_adb", _boom_adb)

    guard = fake_guard()
    shell_calls: list[tuple[str, int]] = []
    screencap_timeouts: list[int] = []

    adb_phone = object.__new__(AdbPhone)
    adb_phone.guard = guard
    adb_phone.serial = "0953925324001286"
    adb_phone.adb = Path("adb.exe")

    def _fake_shell(cmd: str, timeout: int = 15) -> str:
        shell_calls.append((cmd, int(timeout)))
        return (
            "===USR===\n11\n"
            "===FOC===\n"
            "  mCurrentFocus=null\n"
            "  mFocusedWindow=Window{123 u11 com.instagram.android/com.instagram.mainactivity.MainActivity}\n"
            "===ACT===\n"
            "  topResumedActivity=ActivityRecord{abc u11 com.instagram.android/.MainActivity t9}\n"
        )

    def _fake_screencap_bytes(timeout: int = 60) -> bytes:
        screencap_timeouts.append(int(timeout))
        return _png_bytes()

    adb_phone.shell = _fake_shell  # type: ignore[method-assign]
    adb_phone.screencap_bytes = _fake_screencap_bytes  # type: ignore[method-assign]

    now_dt = datetime(2026, 12, 16, 12, 0, 0, tzinfo=WIB)
    scr = SimpleNamespace(phone=adb_phone, guard=guard)
    img = capture_screen_frame_rgb(
        scr,
        platform="instagram",
        expected_user=11,
        deadline=now_dt + timedelta(seconds=6),
        now=lambda: now_dt,
    )
    assert img is not None
    assert len(shell_calls) == 1
    assert shell_calls[0][1] <= 5
    assert screencap_timeouts == [5]

    # VisionScreen without _capture_fn routes through bounded phone.screencap_bytes(timeout<=8s), never capture_frame_adb
    vis = vs.VisionScreen.__new__(vs.VisionScreen)
    vis.guard = guard
    vis.phone = adb_phone
    vis.serial = adb_phone.serial
    vis.adb = adb_phone.adb
    vis._capture_fn = None
    vis.last_frame = None
    vis._ocr_cache_ts = 0.0
    vis._ocr_cache_dhash = None

    shell_calls.clear()
    screencap_timeouts.clear()
    img_vis = capture_screen_frame_rgb(
        vis,
        platform="instagram",
        expected_user=11,
        deadline=now_dt + timedelta(seconds=5),
        now=lambda: now_dt,
    )
    assert img_vis is not None
    assert len(shell_calls) == 1 and shell_calls[0][1] <= 4
    assert screencap_timeouts == [4]

    # Direct VisionScreen.capture_frame(timeout=3) also uses bounded guarded screencap_bytes
    screencap_timeouts.clear()
    vis.stall_detector = vs.StallDetector()
    frame_bgr = vis.capture_frame(timeout=3)
    assert frame_bgr.ndim == 3 and screencap_timeouts == [3]


def test_h_c10_4_step3_ocr_drift_and_step2_creator_change_block_step4(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """H-C10-4 + M-C10-5: Step 3 OCR drift and Step 2 creator drift skip Step 4 without wiping caller app_els."""
    monkeypatch.setenv(IMAGE_CHECK_ENV, "1")
    initial_els = _ig_player_elements("mysteryclipper", "hi")
    ad_ocr_els = [
        *_ig_player_elements("mysteryclipper", "hi"),
        Element(text="Sponsored", bounds=(48, 1700, 240, 1740)),
    ]

    class _DriftOcrScreen(_LiveScreenStub):
        def elements(self, force_ocr: bool = False):
            assert force_ocr is True
            return ad_ocr_els

    scr = _DriftOcrScreen(_rich_image((1080, 2460)))
    stub = _StubClassifier(ImageCheckResult(matched=True, reason="image:virtual_youtuber:0.95", frames_checked=1))
    res = feed_enrich.enrich_feed_niche(
        "instagram",
        scr,
        initial_els,
        brand="vtubers",
        creator="mysteryclipper",
        caption="hi",
        allow_tap_expand=False,
        allow_ocr=True,
        image_classifier=stub,
    )
    assert res.reason == "" and scr.capture_calls == 0 and stub.calls == []

    # Step 2 expand/collapse drifts to a DIFFERENT creator -> Step 4 skips capture (no cross-clip graft)
    trunc_els = [
        *_ig_player_elements("creator_a", ""),
        Element(resource_id=f"{IG_PKG}:id/clips_caption_component", bounds=(48, 1880, 860, 1950)),
        Element(resource_id=f"{IG_PKG}:id/clips_caption_text", text="funny…", bounds=(48, 1880, 860, 1950), clickable=True),
    ]
    expanded_a = [
        *_ig_player_elements("creator_a", ""),
        Element(resource_id=f"{IG_PKG}:id/clips_caption_component", bounds=(48, 1600, 860, 1950)),
        Element(resource_id=f"{IG_PKG}:id/clips_caption_text", text="funny clip still no keyword", bounds=(48, 1600, 860, 1950), clickable=True),
    ]
    drifted_b = _ig_player_elements("creator_b", "different clip")

    class _CreatorDriftScreen(_LiveScreenStub):
        def __init__(self) -> None:
            super().__init__(_rich_image((1080, 2460)))
            self._reads = iter([expanded_a, drifted_b])

        def elements(self, force_ocr: bool = False):
            return next(self._reads, drifted_b)

        def tap_xy(self, _x: int, _y: int) -> None:
            return None

    scr2 = _CreatorDriftScreen()
    res2 = feed_enrich.enrich_feed_niche(
        "instagram",
        scr2,
        trunc_els,
        brand="vtubers",
        creator="creator_a",
        caption="funny…",
        sleep=lambda _s: None,
        allow_tap_expand=True,
        allow_ocr=False,
        image_classifier=stub,
    )
    assert res2.reason == "" and scr2.capture_calls == 0 and stub.calls == []

    # Transient post-expand refresh error fails closed WITHOUT wiping caller app_els (M-C10-5)
    class _TransientErrScreen(_LiveScreenStub):
        def __init__(self) -> None:
            super().__init__(_rich_image((1080, 2460)))
            self._calls = 0

        def elements(self, force_ocr: bool = False):
            self._calls += 1
            if self._calls == 1:
                return expanded_a
            raise RuntimeError("transient u2 dump glitch")

        def tap_xy(self, _x: int, _y: int) -> None:
            return None

    scr3 = _TransientErrScreen()
    res3 = feed_enrich.enrich_feed_niche(
        "instagram",
        scr3,
        trunc_els,
        brand="vtubers",
        creator="creator_a",
        caption="funny…",
        sleep=lambda _s: None,
        allow_tap_expand=True,
        allow_ocr=False,
        image_classifier=stub,
    )
    assert res3.reason == "" and scr3.capture_calls == 0 and len(res3.elements) > 0


def test_h_c10_5_captcha_window_raises_stop_and_benign_video_captions_do_not() -> None:
    """H-C10-5: CaptchaActivity raises NonRecoverableStop; benign active-player video captions do not abort."""
    guard = fake_guard()

    # 1. CaptchaActivity in focused_window -> NonRecoverableStop(kind="captcha"), NOT silent skip
    p_cap = _GuardedPhoneStub(
        guard=guard,
        focus="mCurrentFocus=Window{9 u11 com.zhiliaoapp.musically/com.bytedance.bdturing.CaptchaActivity}",
        fore=(TT_PKG, 11),
    )
    with pytest.raises(NonRecoverableStop) as exc_info:
        capture_screen_frame_rgb(SimpleNamespace(phone=p_cap, guard=guard), platform="tiktok", expected_user=11)
    assert exc_info.value.kind == "captcha" and p_cap.screencap_timeouts == []

    # 2. Benign captions on active IG / TT / YT video players do NOT raise NonRecoverableStop
    for platform, pkg, cap_els in (
        ("instagram", IG_PKG, _ig_player_elements("mysteryclipper", "I'm not a robot lol my 2FA broke forgot password")),
        ("tiktok", TT_PKG, _tt_player_elements("mysteryclipper", "logged out after my 2FA broke I'm not a robot")),
        (
            "youtube",
            YT_PKG,
            [
                *_yt_shorts_elements("@mysteryclipper", ""),
                Element(
                    resource_id=f"{YT_PKG}:id/reel_main_title",
                    text="forgot password and logged out stream",
                    bounds=(48, 1860, 860, 1940),
                ),
            ],
        ),
    ):
        p_ok = _GuardedPhoneStub(guard=guard, focus=f"mCurrentFocus=Window{{1 u11 {pkg}/.Main}}", fore=(pkg, 11))
        img = capture_screen_frame_rgb(
            SimpleNamespace(phone=p_ok, guard=guard),
            platform=platform,
            expected_user=11,
            raw_elements=cap_els,
        )
        assert img is not None, f"benign caption aborted {platform}"

    # 3. Real modal dialog (:id/alertTitle or non-player :id/title) STILL raises NonRecoverableStop
    p_modal = _GuardedPhoneStub(guard=guard, fore=(IG_PKG, 11))
    modal_over_player = [
        *_ig_player_elements("mysteryclipper", "hello"),
        Element(resource_id="android:id/alertTitle", text="Verify you are human", bounds=(100, 800, 980, 900)),
    ]
    with pytest.raises(NonRecoverableStop):
        capture_screen_frame_rgb(
            SimpleNamespace(phone=p_modal, guard=guard),
            platform="instagram",
            expected_user=11,
            raw_elements=modal_over_player,
        )


def test_h_c10_6_ig_tt_skip_ads_live_own_before_enrich_and_fyp_gate_sync(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """H-C10-6 + M-C10-5: ads/LIVE/own accounts never run enrich_feed_niche or pollute TikTok seen_fyp_texts."""
    from robotapp.warmup.instagram import InstagramWarmup
    from robotapp.warmup.tiktok import TikTokWarmup

    enrich_calls: list[str] = []

    def _spy_enrich(plat, _scr, elements, *, creator="", caption="", **_kw):
        enrich_calls.append(f"{plat}:{creator}")
        return feed_enrich.EnrichedFeedResult(
            elements=elements,
            creator=creator,
            caption=caption,
            signals=feed_enrich.extract_niche_signals(plat, elements, creator=creator, caption=caption),
            reason="image:shirakami_fubuki:0.97" if creator == "holosolus" else "",
            source="local_image" if creator == "holosolus" else "none",
            image_used=creator == "holosolus",
        )

    import robotapp.warmup.instagram as ig_mod
    import robotapp.warmup.tiktok as tt_mod

    monkeypatch.setattr(ig_mod, "enrich_feed_niche", _spy_enrich)
    monkeypatch.setattr(tt_mod, "enrich_feed_niche", _spy_enrich)

    # TikTok: LIVE preview -> own account -> real image-matched clip -> whitespace clip
    tt_spec = WarmupSpec(
        job_id="job-tt-h106",
        brand="vtubers",
        brand_id=organic_feed.VTUBERS_BRAND_ID,
        user=11,
        proxy_id="",
        profile_id="prof-vt",
        platform="tiktok",
        day_index=1,
        targets={"watch_time_s": 5},
        niche_keywords={"vtuber"},
        own_handles={"vtubersclips70"},
        test_mode=True,
    )
    tt_frames = iter(
        [
            _tt_player_elements("livehost", "join live"),
            _tt_player_elements("vtubersclips70", "my own post"),
            _tt_player_elements("holosolus", "   "),
            _tt_player_elements("holosolus", "   "),
        ]
    )
    tt_scr = SimpleNamespace(size=lambda: (1080, 2460), elements=lambda force_ocr=False: next(tt_frames, []), press_back=lambda: None)
    tt_drv = WarmupSessionDriver(tt_spec, FakePhone(), tt_scr, emit=lambda _ev: None, sleep=lambda _s: None)
    tt_drv.check_environment = lambda *_a, **_kw: None  # type: ignore[method-assign]
    tt_drv.swipe_next_feed_item = lambda: None  # type: ignore[method-assign]
    tt_drv.maybe_scroll_back = lambda: False  # type: ignore[method-assign]

    def _tt_watch(s: float) -> float:
        tt_drv.watch_s += max(float(s), 6.0)
        return float(s)

    tt_drv.watch_slice_loop = _tt_watch  # type: ignore[method-assign]
    tt_w = object.__new__(TikTokWarmup)
    tt_w.spec = tt_spec
    tt_w.phone = FakePhone()
    tt_w.screen = tt_scr
    tt_w.driver = tt_drv
    tt_w._seeded = False
    tt_w._on_foryou = lambda _e: True
    tt_w._extract_meta = lambda els: (
        next((e.text for e in els if e.resource_id.endswith(":id/title")), ""),
        next((e.text for e in els if e.resource_id.endswith(":id/desc")), ""),
    )
    tt_w._tiktok_live_kind = lambda els: "live_preview" if any("livehost" in e.text for e in els) else ""
    tt_w._is_ad_or_live = lambda _e: False
    tt_w._is_long_session = lambda: False
    tt_w._maybe_engage = lambda *_a: None
    tt_w._feed_loop()

    assert enrich_calls == ["tiktok:holosolus"]
    assert tt_drv.fyp_niche_ratio == 1.0

    # Instagram: sponsored ad -> own account -> real clip
    enrich_calls.clear()
    ig_spec = WarmupSpec(
        job_id="job-ig-h106",
        brand="vtubers",
        brand_id=organic_feed.VTUBERS_BRAND_ID,
        user=11,
        proxy_id="",
        profile_id="prof-vt",
        platform="instagram",
        day_index=1,
        targets={"watch_time_s": 5},
        niche_keywords={"vtuber"},
        own_handles={"horalixscripts8"},
        test_mode=True,
    )
    ig_frames = iter(
        [
            [*_ig_player_elements("brandad", "buy now"), Element(text="Sponsored", bounds=(48, 1700, 240, 1740))],
            _ig_player_elements("horalixscripts8", "own reel"),
            _ig_player_elements("holosolus", "lock in"),
            _ig_player_elements("holosolus", "lock in"),
        ]
    )
    ig_scr = SimpleNamespace(size=lambda: (1080, 2460), elements=lambda force_ocr=False: next(ig_frames, []), press_back=lambda: None)
    ig_drv = WarmupSessionDriver(ig_spec, FakePhone(), ig_scr, emit=lambda _ev: None, sleep=lambda _s: None)
    ig_drv.check_environment = lambda *_a, **_kw: None  # type: ignore[method-assign]
    ig_drv.swipe_next_feed_item = lambda: None  # type: ignore[method-assign]
    ig_drv.maybe_scroll_back = lambda: False  # type: ignore[method-assign]

    def _ig_watch(s: float) -> float:
        if ig_drv.item and ig_drv.item.get("kind") != "ad":
            ig_drv.watch_s += max(float(s), 6.0)
        return float(s)

    ig_drv.watch_slice_loop = _ig_watch  # type: ignore[method-assign]
    ig_w = object.__new__(InstagramWarmup)
    ig_w.spec = ig_spec
    ig_w.phone = FakePhone()
    ig_w.screen = ig_scr
    ig_w.driver = ig_drv
    ig_w._seeded = False
    ig_w._action_blocked = lambda _e: False
    ig_w._extract_meta = lambda els: (
        next((e.text for e in els if e.resource_id.endswith(":id/clips_author_username")), ""),
        next((e.text for e in els if e.resource_id.endswith(":id/clips_caption_text")), ""),
    )
    ig_w._non_niche_watch_left = lambda: 60.0
    ig_w._is_nsf2_long_session = lambda: False
    ig_w._maybe_engage = lambda *_a: None
    ig_w._reels_loop()

    assert enrich_calls == ["instagram:holosolus"]


def test_h_n3_2_nsf2_evidence_audits_search_stream_image_hit_and_rejects_seed_image_only(tmp_path: Path) -> None:
    """H-N3 #2: tools/nsf2_evidence.py accepts backed search_stream image hits and rejects image-only seed claims."""
    import json
    from collections import Counter
    import tools.nsf2_evidence as nsf2_ev

    canon = nsf2_ev._canon()
    assert canon is not None
    fp_crop = canon[1]

    def _build_run(name: str, *, phase: str, image_reason: str | None) -> Path:
        run_dir = tmp_path / name
        crops = run_dir / "playback_crops"
        crops.mkdir(parents=True)
        frames = []
        for idx, stage in enumerate(("start", "middle", "end")):
            arr = np.zeros((160, 160, 3), dtype=np.uint8)
            arr[:, :, idx] = np.linspace(10 + idx * 20, 240, 160, dtype=np.uint8)[None, :]
            arr[:, :, (idx + 1) % 3] = np.linspace(20, 230, 160, dtype=np.uint8)[:, None]
            im = Image.fromarray(arr, mode="RGB")
            rel = f"playback_crops/watch-001-{stage}.png"
            im.save(run_dir / rel)
            fp = fp_crop(im, stage=stage, ts=float(idx * 5))
            frames.append({"stage": stage, "crop_path": rel, "sha256": fp.sha256, "non_blank": True})
        vid = "ig:holosolus:123456"
        metric_events = [
            {"kind": "search", "phase": phase},
            {
                "kind": "watch",
                "phase": phase,
                "video_id": vid,
                "verified_playback": True,
                "full_watch": True,
                "eligible": True,
                "is_niche": True,
                "seconds": 15.0,
            },
        ]
        metrics = nsf2_ev.score(metric_events)
        proof_row = {
            "t": "playback_proof",
            "app": "instagram",
            "video_id": vid,
            "verified": True,
            "reason": "verified_motion_and_identity",
            "spent_s": 15.0,
            "start_identity": ["holosolus", "we just gotta lock in"],
            "middle_identity": ["holosolus", "we just gotta lock in"],
            "end_identity": ["holosolus", "we just gotta lock in"],
            "identity_stable": True,
            "frames": frames,
            "pairs": [{"passed": True}, {"passed": True}],
            "niche_hit": True,
        }
        if image_reason is not None:
            proof_row["image_reason"] = image_reason
        (run_dir / "playback_evidence.json").write_text(
            json.dumps(
                {
                    "app": "instagram",
                    "nsf2_metrics": metrics,
                    "metric_events": metric_events,
                    "evidence": [
                        {"t": "search_reserved", "app": "instagram", "ts": "2026-12-16T12:01:00+07:00", "query": "vtuber"},
                        proof_row,
                    ],
                }
            ),
            encoding="utf-8",
        )
        (run_dir / "report.json").write_text(
            json.dumps(
                {
                    "mode": "live",
                    "vtubers_build_probe": True,
                    "seed_ok": phase == "seed",
                    "vpn_drops": 0,
                    "nsf2_metrics": metrics,
                    "cases": [{"app": "instagram", "kind": phase, "passed": True, "vpn_drops": 0}],
                }
            ),
            encoding="utf-8",
        )
        (run_dir / "events.json").write_text(
            json.dumps(
                [{"t": "seed_profile", "app": "instagram", "ok": True, "expected": "holosolus", "actual": "holosolus"}]
            ),
            encoding="utf-8",
        )
        return run_dir

    start = datetime(2026, 12, 16, 12, 0, 0, tzinfo=WIB)
    key = ("instagram", "2026-12-16T12:01:00+07:00", "vtuber")

    # 1. Valid search_stream image rescue -> ZERO unbacked_credit
    d_stream = _build_run("20261216-120000-000001-instagram-img_stream", phase="search_stream", image_reason="image:shirakami_fubuki:0.97")
    rec_stream, _ = nsf2_ev.audit_attempt(d_stream, "instagram", "img_stream", start, Counter({key: 1}), "ok", canon)
    assert "unbacked_credit" not in rec_stream["problems"]
    assert rec_stream["credited_niche_watches"] == 1

    # 2. Malformed image_reason on search_stream -> rejected as unbacked_credit
    d_bad = _build_run("20261216-120000-000002-instagram-img_bad", phase="search_stream", image_reason="bogus")
    rec_bad, _ = nsf2_ev.audit_attempt(d_bad, "instagram", "img_bad", start, Counter({key: 1}), "ok", canon)
    assert "unbacked_credit" in rec_bad["problems"]

    # 3. Image-only claim on seed phase -> STILL rejected as unbacked_credit (seed remains strictly text-backed)
    d_seed = _build_run("20261216-120000-000003-instagram-img_seed", phase="seed", image_reason="image:shirakami_fubuki:0.97")
    rec_seed, _ = nsf2_ev.audit_attempt(d_seed, "instagram", "img_seed", start, Counter({key: 1}), "ok", canon)
    assert "unbacked_credit" in rec_seed["problems"]


def test_m_c10_3_u2_invalidation_and_yt_pre_ocr_cached_frame_reuse(monkeypatch: pytest.MonkeyPatch) -> None:
    """M-C10-3: U2Screen inputs invalidate cached OCR frame; fresh pre-OCR frame is reused without double screencap."""
    monkeypatch.setenv(IMAGE_CHECK_ENV, "1")
    guard = fake_guard()
    phone = _GuardedPhoneStub(guard=guard, focus=f"mCurrentFocus=Window{{1 u11 {YT_PKG}/.Main}}", fore=(YT_PKG, 11))
    bgr = np.asarray(_rich_image((160, 160)), dtype=np.uint8)[:, :, ::-1]

    u2 = U2Screen.__new__(U2Screen)
    u2.guard = guard
    u2.phone = phone
    u2.device = SimpleNamespace(press=lambda _k: None, window_size=lambda: (1080, 2460))
    u2._attached = True
    u2.serial = phone.serial
    u2.input_driver = None
    u2.last_xml = "<hierarchy id='yt1'/>"
    u2.last_frame = bgr
    u2._last_frame_ts = time.monotonic()
    u2._last_frame_xml = "<hierarchy id='yt1'/>"
    u2._cached_size = (1080, 2460)

    # YouTube Shorts pre-OCR frame reused directly inside enrich_feed_niche Step 4 (0 extra screencaps)
    stub = _StubClassifier(ImageCheckResult(matched=True, reason="image:virtual_youtuber:0.95", frames_checked=1))
    res = feed_enrich.enrich_feed_niche(
        "youtube",
        u2,
        _yt_shorts_elements("@mysteryclipper", "no way lol"),
        brand="vtubers",
        creator="@mysteryclipper",
        caption="no way lol",
        allow_tap_expand=False,
        allow_ocr=False,
        expected_user=11,
        image_classifier=stub,
    )
    assert res.source == "local_image" and phone.screencap_timeouts == []

    # Any mutating U2Screen action (e.g. press_back) invalidates last_frame immediately
    u2.press_back()
    assert u2.last_frame is None and u2._last_frame_ts == 0.0 and u2._last_frame_xml == ""


def test_m_c10_4_captionless_image_items_distinct_ids_clean_text_and_score_feed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """M-C10-4: two captionless image clips by same creator do not collide or leak 'image:' into text/caption."""
    monkeypatch.setenv(IMAGE_CHECK_ENV, "1")
    els1 = _ig_player_elements("holosolus", caption="")
    els2 = [
        *_ig_player_elements("holosolus", caption=""),
        Element(resource_id=f"{IG_PKG}:id/like_count", text="999", bounds=(940, 1510, 1060, 1550)),
    ]
    hashes = iter(["0123456789abcdef", "fedcba9876543210"])

    def _fake_enrich(_plat, _scr, elements, **_kw):
        return feed_enrich.EnrichedFeedResult(
            elements=elements,
            creator="holosolus",
            caption="",
            signals=feed_enrich.extract_niche_signals("instagram", elements, creator="holosolus", caption=""),
            reason="image:shirakami_fubuki:0.97",
            source="local_image",
            image_used=True,
            image_dhash=next(hashes, "aaaaaaaaaaaaaaaa"),
        )

    monkeypatch.setattr(first_post, "enrich_feed_niche", _fake_enrich)
    nav_els = [Element(desc="Reels", text="Reels", bounds=(420, 2250, 620, 2400), clickable=True)]
    reads = iter([nav_els, els1, els2, []])
    driver = SimpleNamespace(
        check_environment=lambda *_a: None,
        safe_tap=lambda _el: True,
        pause=lambda _s: None,
        sleep=lambda _s: None,
        swipe_next_feed_item=lambda: None,
        brand_ref=lambda: "vtubers",
        wall_clock=lambda: datetime(2026, 12, 16, 12, 0, 0, tzinfo=WIB),
        _learned_handles=set(),
        app_package=IG_PKG,
    )
    worker = SimpleNamespace(
        driver=driver,
        screen=SimpleNamespace(size=lambda: (1080, 2460), elements=lambda: next(reads, [])),
        phone=object.__new__(AdbPhone),
        spec=SimpleNamespace(platform="instagram", user=11, test_mode=False, niche_keywords=set(), must_finish_by=None),
        poster=SimpleNamespace(_back_to_feed=lambda: None),
        _extract_meta=lambda e: ("holosolus", "") if e else ("", ""),
    )
    sampled = first_post.PhoneGateReader(worker).feed()
    assert len(sampled) == 2
    assert sampled[0]["id"] != sampled[1]["id"]
    assert all("image:" not in item["text"] for item in sampled)

    # OrganicFeedCollector also keeps both distinct captionless clips with clean caption=""
    spec_org = WarmupSpec(
        job_id="job-org-capless",
        brand="vtubers",
        brand_id=organic_feed.VTUBERS_BRAND_ID,
        user=11,
        proxy_id="",
        profile_id="prof-vt",
        platform="instagram",
        day_index=1,
        targets={"watch_time_s": 60},
        niche_keywords={"vtuber"},
        test_mode=False,
    )
    col = organic_feed.OrganicFeedCollector(spec_org, organic_feed.VTUBERS_BRAND_ID)
    tab = Element(desc="Reels", text="Reels", bounds=(420, 2250, 620, 2400), selected=True)
    assert col.observe([*els1, tab], creator="holosolus", caption="", image_reason="image:shirakami_fubuki:0.97", image_dhash="1111111111111111") is True
    assert col.observe([*els2, tab], creator="holosolus", caption="", image_reason="image:shirakami_fubuki:0.97", image_dhash="2222222222222222") is True
    assert col.total == 2 and col.hits == 2
    assert all(item.caption == "" for item in col.items)

    # nichebench.score_feed accepts captionless image_reason items even if raw_text fails real_feed_text
    res = SimpleNamespace(feed_total=0, feed_hits=0)
    nichebench.score_feed(
        res,
        [{"id": "in:reels:abc", "creator": "reels", "text": "reels", "image_reason": "image:virtual_youtuber:0.95"}],
        limit=5,
    )
    assert res.feed_total == 1 and res.feed_hits == 1


def test_m_c10_5_first_post_collect_and_low_notes(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """M-C10-5 + LOW notes: fatal stops propagate from first_post.collect(); henya_the_genius is a VTuber; close() race-safe."""
    # 1. first_post.collect() re-raises OutsideWindow, LockHeld, AdbLinkLostError, NonRecoverableStop
    for exc in (
        OutsideWindow("closed"),
        LockHeld("held"),
        AdbLinkLostError("shell", 1, "offline"),
        NonRecoverableStop("captcha", scope="brand", kind="captcha"),
    ):
        class _RaisingReader:
            platform = "youtube"

            def __init__(self, _w):
                pass

            def feed(self):
                raise exc

        monkeypatch.setattr(first_post, "PhoneGateReader", _RaisingReader)
        worker = SimpleNamespace(
            driver=SimpleNamespace(handle="horalixscripts8"),
            spec=SimpleNamespace(account_handle="horalixscripts8", platform="youtube"),
        )
        with pytest.raises(type(exc)):
            first_post.collect(worker, [])

    # 2. LOW: henya_the_genius is a real VShojo VTuber (not in _VT_NON_CHARACTER_BASES)
    assert is_vtuber_character_tag("henya_the_genius") is True

    # 3. LOW: classify_frame() handles concurrent close() cleanly using snapshotted _Stage1State/_Stage2State
    monkeypatch.setenv("ROBOTAPP_ML_NICHE", "0")
    clf = LocalImageNicheClassifier()
    idx = _synthetic_wd_index()
    fake_vec = np.ones((1, 512), dtype=np.float32)
    fake_probs = np.zeros((1, len(idx.names)), dtype=np.float32)
    fake_probs[0, idx.vt_idx] = 0.96
    fake_probs[0, idx.humanoid_indices[0]] = 0.90

    class _ClosingSess:
        def run(self, *_a):
            clf.close()
            return [fake_probs]

    st1 = niche_image._Stage1State(
        sess=SimpleNamespace(run=lambda *_a: [fake_vec]),
        input_name="pixel_values",
        pos_embeds=np.ones((1, 512), dtype=np.float32),
        neg_embeds=np.zeros((1, 512), dtype=np.float32),
    )
    st2 = niche_image._Stage2State(sess=_ClosingSess(), input_name="input", size=448, index=idx)
    clf._stage1 = st1
    clf._stage2 = st2
    res = clf.classify_frame(_rich_image((160, 160)), brand="vtubers")
    assert res.matched is True and res.stage == "stage2_wd_hit" and len(res.frame_dhash) == 16

    # 4. M-C10-5: cli.cmd_warmup explicit sample_feed_niche propagates OutsideWindow & routes NonRecoverableStop -> EXIT_NEEDS
    import json
    from robotapp import cli, warmup
    from robotapp.config import Settings

    tmp = tmp_path / "cli_c10"
    tmp.mkdir()
    spec_path = tmp / "spec.json"
    spec_path.write_text(
        json.dumps(
            {
                "proto": 1,
                "job_id": "job-cli-c10",
                "brand": "vtubers",
                "brand_id": organic_feed.VTUBERS_BRAND_ID,
                "user": 11,
                "proxy_id": "",
                "profile_id": "prof-vt",
                "platform": "youtube",
                "day_index": 1,
                "targets": {"watch_time_s": 10},
                "niche_keywords": ["vtuber"],
                "account_handle": "vtubersclips90",
            }
        ),
        encoding="utf-8",
    )
    fake_adb_phone = object.__new__(AdbPhone)
    fake_adb_phone.serial = "fake-adb"

    def _healthy_shell(cmd: str, timeout: float = 20) -> str:
        if "/proc/meminfo" in cmd:
            return "MemTotal: 7938048 kB\nMemAvailable: 3891200 kB\nSwapTotal: 3145724 kB\nSwapFree: 2621440 kB\n"
        if "/proc/loadavg" in cmd:
            return "1.20 1.10 1.00 1/500 1234\n"
        if "dumpsys battery" in cmd:
            return "level: 85\ntemperature: 350\nstatus: 2\n"
        return ""

    from robotapp.adb import Battery

    monkeypatch.setattr(fake_adb_phone, "shell", _healthy_shell)
    monkeypatch.setattr(fake_adb_phone, "battery", lambda: Battery(85, 35.0, "2"))
    monkeypatch.setattr(fake_adb_phone, "focused_window", lambda: "")
    monkeypatch.setattr(fake_adb_phone, "users", lambda: [])
    monkeypatch.setattr("robotapp.health.batch_shell", lambda *_a, **_kw: None)

    class _DoneWorker:
        package = YT_PKG

        def __init__(self, drv, journal=None):
            self.driver = drv
            self.spec = drv.spec
            self.phone = drv.phone
            self.screen = drv.screen
            self.poster = SimpleNamespace(_open=lambda: None, _back_to_feed=lambda: None)

        def run(self):
            return self.driver.build_result("done")

    monkeypatch.setattr(warmup, "YouTubeWarmup", _DoneWorker)
    monkeypatch.setattr(cli, "build", lambda *_a, **_kw: (fake_adb_phone, None))
    monkeypatch.setattr(cli, "screen_for", lambda *_a: SimpleNamespace())
    monkeypatch.setattr(cli, "ensure_vpn", lambda *_a, **_kw: True)
    monkeypatch.setattr(cli, "build_mode", lambda: False)
    monkeypatch.setattr(cli, "emit", lambda _ev: None)
    for helper in ("_wake_screen", "enter_space", "restore_stock_ime", "_cleanup_space"):
        monkeypatch.setattr(cli, helper, lambda *_a, **_kw: None)
    monkeypatch.setattr(cli.timezone, "to_us", lambda *_a: None)
    import robotapp.vpn as vpn_mod

    monkeypatch.setattr(vpn_mod, "ensure_standby_active", lambda *_a, **_kw: None)
    monkeypatch.setattr(vpn_mod, "whitelist_doze", lambda *_a, **_kw: None)

    monkeypatch.setattr(
        first_post,
        "PhoneGateReader",
        lambda _w: SimpleNamespace(feed=lambda: (_ for _ in ()).throw(OutsideWindow("closed"))),
    )
    with pytest.raises(OutsideWindow):
        cli.cmd_warmup(SimpleNamespace(file=str(spec_path), sample_feed_niche=True), Settings(data_dir=tmp))

    monkeypatch.setattr(
        first_post,
        "PhoneGateReader",
        lambda _w: SimpleNamespace(
            feed=lambda: (_ for _ in ()).throw(NonRecoverableStop("captcha", scope="brand", kind="captcha"))
        ),
    )
    rc = cli.cmd_warmup(SimpleNamespace(file=str(spec_path), sample_feed_niche=True), Settings(data_dir=tmp))
    assert rc == cli.EXIT_NEEDS

    # 5. LOW: search_stream._watch_item skips image check when either creator OR match_creator is own account
    from robotapp.warmup import search_stream

    monkeypatch.setenv(IMAGE_CHECK_ENV, "1")
    called: list[bool] = []
    monkeypatch.setattr(
        niche_image,
        "check_live_screen_niche",
        lambda *_a, **_kw: called.append(True) or ImageCheckResult(matched=False),
    )
    ss_spec = WarmupSpec(
        job_id="job-ss-own",
        brand="vtubers",
        brand_id=organic_feed.VTUBERS_BRAND_ID,
        user=11,
        proxy_id="",
        profile_id="prof-vt",
        platform="instagram",
        day_index=1,
        targets={"watch_time_s": 60},
        niche_keywords={"vtuber"},
        own_handles={"horalixscripts8"},
        account_handle="horalixscripts8",
        test_mode=False,
    )
    ss_drv = WarmupSessionDriver(
        ss_spec,
        object.__new__(AdbPhone),
        _LiveScreenStub(_rich_image((1080, 2460))),
        emit=lambda _ev: None,
        sleep=lambda _s: None,
    )
    ss_drv.watch_slice_loop = lambda s: float(s)  # type: ignore[method-assign]
    # Primary handle in elements is "othercreator", while caller creator is own account -> MUST skip!
    search_stream._watch_item(
        ss_drv,
        _ig_player_elements("othercreator", "hello"),
        "horalixscripts8",
        "hello",
        watch_left=30.0,
        metadata=lambda _e: ("horalixscripts8", "hello"),
        like_button=lambda _e: None,
    )
    assert called == []


def test_cycle12_residuals_batched_focus_ocr_subtitles_seed_image_block_and_timeout(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Cycle 12 residuals: H-C10-3 multi-line FOC/ANR/mLastResumedActivity, H-C10-5 OCR/YT Litho, H-N3 #2 seed block, M-C12-5 TimeoutExpired."""
    import json
    import subprocess
    from collections import Counter
    import tools.nsf2_evidence as nsf2_ev
    from robotapp import cli, warmup
    from robotapp.config import Settings

    guard = fake_guard()

    # 1. H-C10-3: multi-line FOC with line-0 MainActivity and line-1 ChallengeActivity -> NonRecoverableStop
    adb_phone = object.__new__(AdbPhone)
    adb_phone.guard = guard
    adb_phone.serial = "0953925324001286"
    adb_phone.adb = Path("adb.exe")
    adb_phone.shell = lambda _cmd, timeout=15: (  # type: ignore[method-assign]
        "===USR===\n11\n"
        "===FOC===\n"
        "  mCurrentFocus=Window{1 u11 com.instagram.android/.MainActivity}\n"
        "  mFocusedWindow=Window{2 u11 com.instagram.android/com.instagram.challenge.ChallengeActivity}\n"
        "===ACT===\n"
        "  topResumedActivity=ActivityRecord{abc u11 com.instagram.android/.MainActivity t9}\n"
    )
    with pytest.raises(NonRecoverableStop):
        capture_screen_frame_rgb(SimpleNamespace(phone=adb_phone, guard=guard), platform="instagram", expected_user=11)

    # 2. H-C10-3: ANR overlay over Instagram -> returns None (fail closed), even if topResumedActivity is Instagram
    adb_phone.shell = lambda _cmd, timeout=15: (  # type: ignore[method-assign]
        "===USR===\n11\n"
        "===FOC===\n"
        "  mCurrentFocus=Window{9 u0 Application Not Responding: system}\n"
        "===ACT===\n"
        "  topResumedActivity=ActivityRecord{abc u11 com.instagram.android/.MainActivity t9}\n"
    )
    assert capture_screen_frame_rgb(SimpleNamespace(phone=adb_phone, guard=guard), platform="instagram", expected_user=11) is None

    # 3. H-C10-3: stale mLastResumedActivity is ignored when no topResumedActivity / mResumedActivity exists
    _, _, fore = niche_image._parse_batched_guard_output(
        "===USR===\n11\n===FOC===\n===ACT===\n"
        "  mLastResumedActivity=ActivityRecord{old u11 com.instagram.android/.MainActivity t1}\n"
    )
    assert fore == ("", 11)

    # 4. M-C12-5: subprocess.TimeoutExpired returns None cleanly & disables RELINK_ROUNDS during optional check
    seen_rounds: list[int] = []

    def _timeout_shell(_cmd: str, timeout: int = 15) -> str:
        seen_rounds.append(adb_phone.RELINK_ROUNDS)
        raise subprocess.TimeoutExpired(cmd="adb", timeout=timeout)

    adb_phone.shell = _timeout_shell  # type: ignore[method-assign]
    assert capture_screen_frame_rgb(SimpleNamespace(phone=adb_phone, guard=guard), platform="instagram", expected_user=11) is None
    assert seen_rounds == [0]
    assert adb_phone.RELINK_ROUNDS == AdbPhone.RELINK_ROUNDS

    # 5. H-C10-5: active-player vision:ocr subtitles, YT Shorts Litho rid="" captions, and TT :id/ptm do not abort
    p_yt = _GuardedPhoneStub(guard=guard, focus=f"mCurrentFocus=Window{{1 u11 {YT_PKG}/.Main}}", fore=(YT_PKG, 11))
    yt_litho_and_ocr = [
        *_yt_shorts_elements("@mysteryclipper", "I'm not a robot forgot password 2FA logged out"),
        Element(resource_id="vision:ocr", text="verify you are human forgot password", bounds=(100, 900, 900, 1000)),
    ]
    assert (
        capture_screen_frame_rgb(
            SimpleNamespace(phone=p_yt, guard=guard),
            platform="youtube",
            expected_user=11,
            raw_elements=yt_litho_and_ocr,
        )
        is not None
    )

    p_tt = _GuardedPhoneStub(guard=guard, focus=f"mCurrentFocus=Window{{1 u11 {TT_PKG}/.Main}}", fore=(TT_PKG, 11))
    tt_meta_els = [
        *_tt_player_elements("mysteryclipper", "cool clip"),
        Element(resource_id=f"{TT_PKG}:id/ptm", text="original sound - forgot password", bounds=(48, 1960, 760, 2020)),
    ]
    assert (
        capture_screen_frame_rgb(
            SimpleNamespace(phone=p_tt, guard=guard),
            platform="tiktok",
            expected_user=11,
            raw_elements=tt_meta_els,
        )
        is not None
    )

    # 6. H-N3 #2: kind=="seed" rejects phase=="search_stream" image credit, sub-0.50 scores, and vetoed non-VTuber tags
    canon = nsf2_ev._canon()
    assert canon is not None
    fp_crop = canon[1]

    def _make_attempt(name: str, *, report_kind: str, watch_phase: str, img_reason: str) -> Path:
        run_dir = tmp_path / name
        (run_dir / "playback_crops").mkdir(parents=True)
        frames = []
        for idx, stage in enumerate(("start", "middle", "end")):
            arr = np.zeros((160, 160, 3), dtype=np.uint8)
            arr[:, :, idx] = np.linspace(15 + idx * 15, 240, 160, dtype=np.uint8)[None, :]
            arr[:, :, (idx + 1) % 3] = np.linspace(30, 220, 160, dtype=np.uint8)[:, None]
            im = Image.fromarray(arr, mode="RGB")
            rel = f"playback_crops/watch-001-{stage}.png"
            im.save(run_dir / rel)
            fp = fp_crop(im, stage=stage, ts=float(idx * 5))
            frames.append({"stage": stage, "crop_path": rel, "sha256": fp.sha256, "non_blank": True})
        vid = "ig:holosolus:999"
        mevs = [
            {"kind": "search", "phase": watch_phase},
            {
                "kind": "watch",
                "phase": watch_phase,
                "video_id": vid,
                "verified_playback": True,
                "full_watch": True,
                "eligible": True,
                "is_niche": True,
                "seconds": 15.0,
            },
        ]
        metrics = nsf2_ev.score(mevs)
        (run_dir / "playback_evidence.json").write_text(
            json.dumps(
                {
                    "app": "instagram",
                    "nsf2_metrics": metrics,
                    "metric_events": mevs,
                    "evidence": [
                        {"t": "search_reserved", "app": "instagram", "ts": "2026-12-16T12:01:00+07:00", "query": "vtuber"},
                        {
                            "t": "playback_proof",
                            "app": "instagram",
                            "video_id": vid,
                            "verified": True,
                            "reason": "verified_motion_and_identity",
                            "spent_s": 15.0,
                            "start_identity": ["holosolus", "lock in"],
                            "middle_identity": ["holosolus", "lock in"],
                            "end_identity": ["holosolus", "lock in"],
                            "identity_stable": True,
                            "frames": frames,
                            "pairs": [{"passed": True}, {"passed": True}],
                            "niche_hit": True,
                            "image_reason": img_reason,
                        },
                    ],
                }
            ),
            encoding="utf-8",
        )
        (run_dir / "report.json").write_text(
            json.dumps(
                {
                    "mode": "live",
                    "vtubers_build_probe": True,
                    "seed_ok": report_kind == "seed",
                    "vpn_drops": 0,
                    "nsf2_metrics": metrics,
                    "cases": [{"app": "instagram", "kind": report_kind, "passed": True, "vpn_drops": 0}],
                }
            ),
            encoding="utf-8",
        )
        (run_dir / "events.json").write_text("[]", encoding="utf-8")
        return run_dir

    start = datetime(2026, 12, 16, 12, 0, 0, tzinfo=WIB)
    key = ("instagram", "2026-12-16T12:01:00+07:00", "vtuber")
    # kind=="seed" with phase=="search_stream" + image_reason MUST be rejected
    d_seed_mix = _make_attempt("20261216-120000-000010-instagram-mix", report_kind="seed", watch_phase="search_stream", img_reason="image:shirakami_fubuki:0.97")
    r_mix, _ = nsf2_ev.audit_attempt(d_seed_mix, "instagram", "mix", start, Counter({key: 1}), "ok", canon)
    assert "unbacked_credit" in r_mix["problems"]
    # Sub-threshold score (0.49) and vetoed non-VTuber character (hu_tao_(genshin_impact)) MUST be rejected
    d_low = _make_attempt("20261216-120000-000011-instagram-low", report_kind="search_stream", watch_phase="search_stream", img_reason="image:shirakami_fubuki:0.49")
    r_low, _ = nsf2_ev.audit_attempt(d_low, "instagram", "low", start, Counter({key: 1}), "ok", canon)
    assert "unbacked_credit" in r_low["problems"]
    d_nonvt = _make_attempt("20261216-120000-000012-instagram-nonvt", report_kind="search_stream", watch_phase="search_stream", img_reason="image:hu_tao_(genshin_impact):0.99")
    r_nonvt, _ = nsf2_ev.audit_attempt(d_nonvt, "instagram", "nonvt", start, Counter({key: 1}), "ok", canon)
    assert "unbacked_credit" in r_nonvt["problems"]

    # 7. H-C12-2: plain NeedsHuman from worker.run() does not crash with AttributeError on stop.kind
    tmp_nh = tmp_path / "cli_nh"
    tmp_nh.mkdir()
    sp = tmp_nh / "spec.json"
    sp.write_text(
        json.dumps(
            {
                "proto": 1,
                "job_id": "job-nh-plain",
                "brand": "vtubers",
                "brand_id": organic_feed.VTUBERS_BRAND_ID,
                "user": 11,
                "proxy_id": "",
                "profile_id": "prof-vt",
                "platform": "youtube",
                "day_index": 1,
                "targets": {"watch_time_s": 10},
                "niche_keywords": ["vtuber"],
            }
        ),
        encoding="utf-8",
    )

    class _PlainNeedsHumanWorker:
        package = YT_PKG

        def __init__(self, drv, journal=None):
            self.driver = drv
            self.spec = drv.spec
            self.phone = drv.phone
            self.screen = drv.screen
            self.poster = SimpleNamespace(_open=lambda: None, _back_to_feed=lambda: None)

        def run(self):
            raise NeedsHuman("manual login needed")

    emitted: list[dict] = []
    monkeypatch.setattr(warmup, "YouTubeWarmup", _PlainNeedsHumanWorker)
    monkeypatch.setattr(cli, "build", lambda *_a, **_kw: (FakePhone(), None))
    monkeypatch.setattr(cli, "emit", emitted.append)
    for helper in ("_wake_screen", "enter_space", "restore_stock_ime", "_cleanup_space"):
        monkeypatch.setattr(cli, helper, lambda *_a, **_kw: None)
    monkeypatch.setattr(cli.timezone, "to_us", lambda *_a: None)
    rc_nh = cli.cmd_warmup(SimpleNamespace(file=str(sp), sample_feed_niche=False), Settings(data_dir=tmp_nh))
    assert rc_nh == cli.EXIT_NEEDS
    assert any(e.get("t") == "needs" and e.get("reason_code") == "needs_human" for e in emitted)


def test_live_systemui_chrome_allows_capture_while_systemui_overlays_still_block() -> None:
    """Live img_ig_1 regression: permanent top status bar & bottom nav bar must NOT block Step 4 image capture."""
    guard = fake_guard()
    phone = _GuardedPhoneStub(guard=guard, focus=f"mCurrentFocus=Window{{1 u11 {IG_PKG}/.Main}}", fore=(IG_PKG, 11))

    # Real Infinix Android 13 permanent status-bar & 3-button nav-bar SystemUI chrome alongside Instagram Reels
    live_chrome_els = [
        *_ig_player_elements("catt_vt", "She was a willing participant"),
        Element(resource_id="com.android.systemui:id/status_bar_container", bounds=(0, 0, 1080, 108)),
        Element(resource_id="com.android.systemui:id/clock", text="12:27 PM", desc="12:27 PM", bounds=(60, 0, 224, 108)),
        Element(resource_id="com.android.systemui:id/battery", bounds=(952, 0, 1020, 108)),
        Element(resource_id="com.android.systemui:id/navigation_bar_frame", bounds=(150, 2340, 930, 2460)),
        Element(resource_id="com.android.systemui:id/back", desc="Back", bounds=(690, 2340, 930, 2460)),
        Element(resource_id="com.android.systemui:id/home", desc="Home", bounds=(420, 2340, 660, 2460)),
        Element(resource_id="com.android.systemui:id/recent_apps", desc="Overview", bounds=(150, 2340, 390, 2460)),
    ]
    assert niche_image._has_blocking_systemui_overlay(live_chrome_els) is False
    img = capture_screen_frame_rgb(
        SimpleNamespace(phone=phone, guard=guard),
        platform="instagram",
        expected_user=11,
        raw_elements=live_chrome_els,
    )
    assert img is not None and len(phone.screencap_timeouts) == 1

    # Real SystemUI overlays (notification shade, USB dialog, keyguard, mid-screen widget) MUST still block capture
    for bad_el in (
        Element(resource_id="com.android.systemui:id/notification_panel", bounds=(0, 0, 1080, 1900)),
        Element(resource_id="com.android.systemui:id/dialog", text="USB debugging", bounds=(0, 0, 1080, 500)),
        Element(resource_id="com.android.systemui:id/keyguard_indication_area", bounds=(0, 2200, 1080, 2400)),
        Element(resource_id="com.android.systemui:id/custom_overlay", bounds=(100, 700, 980, 1100)),
    ):
        assert niche_image._has_blocking_systemui_overlay([*live_chrome_els, bad_el]) is True
        p_blocked = _GuardedPhoneStub(guard=guard, focus=f"mCurrentFocus=Window{{1 u11 {IG_PKG}/.Main}}", fore=(IG_PKG, 11))
        assert (
            capture_screen_frame_rgb(
                SimpleNamespace(phone=p_blocked, guard=guard),
                platform="instagram",
                expected_user=11,
                raw_elements=[*live_chrome_els, bad_el],
            )
            is None
        )
        assert p_blocked.screencap_timeouts == []


# ---------------------------------------------------------------------------
# Optional real-ONNX integration check on saved frames (skipped if weights absent)
# ---------------------------------------------------------------------------


def _find_saved_frame(pattern: str) -> Path | None:
    parent = Path(__file__).resolve().parents[2]
    for candidate in sorted(parent.glob(pattern)):
        if candidate.is_file():
            return candidate
    return None


@pytest.mark.skipif(
    not LocalImageNicheClassifier().is_ready(),
    reason="local ONNX models not present in this environment",
)
def test_real_onnx_cascade_on_saved_frames_if_present(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ROBOTAPP_ML_NICHE", "0")
    holosolus = _find_saved_frame("RobotApp*/data/nichebench/*-instagram-fx_b6_ig_stream_2/playback_crops/watch-009-middle.png")
    taotan = _find_saved_frame("RobotApp*/data/nichebench/*-tiktok-pm_tt_stream_1912/playback_crops/watch-008-middle.png")
    chiikawa = _find_saved_frame("RobotApp/data/shots/nfp-probe-fail-2125*.png")
    if holosolus is None or taotan is None:
        pytest.skip("saved local benchmark frames not present")

    clf = LocalImageNicheClassifier()
    try:
        r_holo = clf.classify_frame(holosolus, brand="vtubers", already_cropped=True)
        assert r_holo.matched is True
        assert r_holo.stage == "stage2_wd_hit"
        assert r_holo.wd_score >= 0.90
        assert r_holo.reason.startswith("image:")

        r_cos = clf.classify_frame(taotan, brand="vtubers", already_cropped=True)
        assert r_cos.matched is False

        if chiikawa is not None:
            r_chi = clf.classify_frame(chiikawa, brand="vtubers")
            assert r_chi.matched is False
    finally:
        clf.close()

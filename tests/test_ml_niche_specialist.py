"""Offline unit, safety-contract, synthetic-ONNX CPU latency, and Colab packager tests for Specialist M1.

Strictly offline: ZERO ADB calls, ZERO GUI windows, ZERO network calls, ZERO PyTorch required.
Uses a minimal pure-Python ONNX protobuf builder so real ``onnxruntime.InferenceSession`` executes
synthetic M1a text and M1b vision ONNX models directly on CPU.
"""

from __future__ import annotations

import json
import struct
import zipfile
from pathlib import Path
from typing import Any, Sequence

import numpy as np
import pytest
from PIL import Image

from ml.niche_specialist import (
    DRIVE_ROOT_SUBPATH,
    FORBIDDEN_DRIVE_TOKENS,
    M1A_DEFAULT_BACKBONE,
    M1A_DEFAULT_MAX_LENGTH,
    PROMOTION_GATES,
    SHORT_CROP_BOX,
    VISUAL_CLASSES,
    VISUAL_EMBED_DIM,
)
from ml.niche_specialist.colab.env_bootstrap import (
    assert_drive_path_isolated,
    autotune_training_config,
    bootstrap_colab_runtime,
    detect_gpu_profile,
    mount_google_drive,
    write_sha256_manifest,
)
from ml.niche_specialist.colab.generate_notebook import (
    NOTEBOOK_FILENAME,
    build_m1_notebook,
    validate_notebook_dict,
    validate_notebook_file,
)
from ml.niche_specialist.colab.package_bundle import (
    is_blocked_path,
    pack_training_bundle,
    unpack_trained_artifacts,
    verify_bundle,
)
from ml.niche_specialist.colab.train_niche_text import (
    augment_brand_summary,
    build_arg_parser as build_m1a_arg_parser,
    compute_sample_niche_weight,
    export_onnx_legacy_safe,
    fit_per_head_temperatures,
    select_precision_first_threshold,
    strip_topic_segment,
    validate_student_backbone,
)
from ml.niche_specialist.colab.train_niche_vision import (
    apply_short_crop_box,
    build_arg_parser as build_m1b_arg_parser,
    calibrate_vision_thresholds,
    compute_effective_class_weights,
    compute_sampler_weights,
    compute_vision_multiclass_metrics,
    fit_multiclass_temperature,
)
from ml.niche_specialist.eval import (
    check_promotion_gates,
    compute_binary_metrics,
    compute_multiclass_metrics,
    evaluate_ml_candidate,
    select_balanced_local_vision_rows,
)
from ml.niche_specialist.harvest import (
    build_text_and_vision_datasets,
    enhance_r2_train_val_splits,
    load_brand_profiles,
    write_harvest_outputs,
)
from ml.niche_specialist.schema import audit_zero_leakage
from robotapp.errors import NonRecoverableStop
from robotapp.ui import Element
from robotapp.warmup import feed_enrich, niche_image, niche_ml
from robotapp.warmup.niche_ml import (
    LocalNicheMLClassifier,
    _WordPieceTokenizerAdapter,
    build_brand_summary,
    crop_video_canvas,
    is_ml_niche_enabled,
    is_off_limits_brand,
    is_own_account,
    unload_ml_niche_classifier,
)


# ---------------------------------------------------------------------------
# Pure-Python Minimal ONNX Opset-17 Protobuf Builder (Zero `onnx` package dep)
# ---------------------------------------------------------------------------

def _pb_varint(value: int) -> bytes:
    if value < 0:
        value &= (1 << 64) - 1
    out = bytearray()
    while True:
        b = value & 0x7F
        value >>= 7
        if value:
            out.append(b | 0x80)
        else:
            out.append(b)
            break
    return bytes(out)


def _pb_key(field_num: int, wire_type: int) -> bytes:
    return _pb_varint((field_num << 3) | wire_type)


def _pb_int(field_num: int, value: int) -> bytes:
    return _pb_key(field_num, 0) + _pb_varint(value)


def _pb_bytes(field_num: int, data: bytes) -> bytes:
    return _pb_key(field_num, 2) + _pb_varint(len(data)) + data


def _pb_str(field_num: int, text: str) -> bytes:
    return _pb_bytes(field_num, text.encode("utf-8"))


def _onnx_dim(val: int | str) -> bytes:
    if isinstance(val, int):
        return _pb_int(1, val)
    return _pb_str(2, val)


def _onnx_value_info(name: str, elem_type: int, dims: Sequence[int | str]) -> bytes:
    shape = b"".join(_pb_bytes(1, _onnx_dim(d)) for d in dims)
    tensor_t = _pb_int(1, elem_type) + _pb_bytes(2, shape)
    type_proto = _pb_bytes(1, tensor_t)
    return _pb_str(1, name) + _pb_bytes(2, type_proto)


def _onnx_tensor_f32(name: str, arr: np.ndarray) -> bytes:
    a = np.ascontiguousarray(arr, dtype=np.float32)
    body = b"".join(_pb_int(1, int(d)) for d in a.shape)
    body += _pb_int(2, 1)  # TensorProto.FLOAT = 1
    body += _pb_str(8, name)
    body += _pb_bytes(9, a.tobytes())
    return body


def _onnx_attr_int(name: str, val: int) -> bytes:
    return _pb_str(1, name) + _pb_int(3, val) + _pb_int(20, 2)  # INT=2


def _onnx_attr_ints(name: str, vals: Sequence[int]) -> bytes:
    return _pb_str(1, name) + b"".join(_pb_int(8, int(v)) for v in vals) + _pb_int(20, 7)  # ints field=8, INTS=7


def _onnx_node(op_type: str, inputs: Sequence[str], outputs: Sequence[str], attrs: Sequence[bytes] = ()) -> bytes:
    body = b"".join(_pb_str(1, i) for i in inputs)
    body += b"".join(_pb_str(2, o) for o in outputs)
    body += _pb_str(4, op_type)
    body += b"".join(_pb_bytes(5, a) for a in attrs)
    return body


def _onnx_model(graph: bytes, opset: int = 17) -> bytes:
    opset_import = _pb_str(1, "") + _pb_int(2, opset)
    return (
        _pb_int(1, 8)  # ir_version = 8
        + _pb_str(2, "m1_test_builder")
        + _pb_bytes(7, graph)
        + _pb_bytes(8, opset_import)
    )


def write_synthetic_m1a_onnx(path: Path, *, bias: Sequence[float] = (4.0, -4.0, 3.0), weight: Sequence[float] = (0.0, 0.0, 0.0)) -> None:
    """Create a real runnable ONNX opset-17 M1a model: (input_ids, attention_mask, token_type_ids) -> logits[B, 3]."""
    w = np.array([list(weight)], dtype=np.float32)  # [1, 3]
    b = np.array([list(bias)], dtype=np.float32)    # [1, 3]
    nodes = [
        _onnx_node("Cast", ["input_ids"], ["ids_f"], [_onnx_attr_int("to", 1)]),
        _onnx_node("ReduceMean", ["ids_f"], ["mean_id"], [_onnx_attr_ints("axes", [1]), _onnx_attr_int("keepdims", 1)]),
        _onnx_node("MatMul", ["mean_id", "W"], ["mm"]),
        _onnx_node("Add", ["mm", "B"], ["logits"]),
    ]
    inits = [_onnx_tensor_f32("W", w), _onnx_tensor_f32("B", b)]
    inputs = [
        _onnx_value_info("input_ids", 7, ["batch", "seq"]),       # INT64 = 7
        _onnx_value_info("attention_mask", 7, ["batch", "seq"]),
        _onnx_value_info("token_type_ids", 7, ["batch", "seq"]),
    ]
    outputs = [_onnx_value_info("logits", 1, ["batch", 3])]
    graph = (
        b"".join(_pb_bytes(1, n) for n in nodes)
        + _pb_str(2, "m1a_synthetic")
        + b"".join(_pb_bytes(5, i) for i in inits)
        + b"".join(_pb_bytes(11, x) for x in inputs)
        + b"".join(_pb_bytes(12, y) for y in outputs)
    )
    path.write_bytes(_onnx_model(graph, opset=17))


def write_synthetic_m1b_onnx(path: Path, *, class_bias: Sequence[float]) -> None:
    """Create a real runnable ONNX opset-17 M1b model: pixel_values[B,3,224,224] -> (class_logits[B,12], visual_embed[B,128])."""
    assert len(class_bias) == len(VISUAL_CLASSES)
    w_cls = np.zeros((3, len(VISUAL_CLASSES)), dtype=np.float32)
    b_cls = np.array([list(class_bias)], dtype=np.float32)
    w_emb = np.zeros((3, VISUAL_EMBED_DIM), dtype=np.float32)
    w_emb[0, 0] = 1.0
    b_emb = np.zeros((1, VISUAL_EMBED_DIM), dtype=np.float32)
    b_emb[0, 0] = 1.0

    nodes = [
        _onnx_node("GlobalAveragePool", ["pixel_values"], ["gap"]),
        _onnx_node("Flatten", ["gap"], ["flat"], [_onnx_attr_int("axis", 1)]),
        _onnx_node("MatMul", ["flat", "W_cls"], ["mm_cls"]),
        _onnx_node("Add", ["mm_cls", "B_cls"], ["class_logits"]),
        _onnx_node("MatMul", ["flat", "W_emb"], ["mm_emb"]),
        _onnx_node("Add", ["mm_emb", "B_emb"], ["visual_embed"]),
    ]
    inits = [
        _onnx_tensor_f32("W_cls", w_cls),
        _onnx_tensor_f32("B_cls", b_cls),
        _onnx_tensor_f32("W_emb", w_emb),
        _onnx_tensor_f32("B_emb", b_emb),
    ]
    inputs = [_onnx_value_info("pixel_values", 1, ["batch", 3, 224, 224])]
    outputs = [
        _onnx_value_info("class_logits", 1, ["batch", len(VISUAL_CLASSES)]),
        _onnx_value_info("visual_embed", 1, ["batch", VISUAL_EMBED_DIM]),
    ]
    graph = (
        b"".join(_pb_bytes(1, n) for n in nodes)
        + _pb_str(2, "m1b_synthetic")
        + b"".join(_pb_bytes(5, i) for i in inits)
        + b"".join(_pb_bytes(11, x) for x in inputs)
        + b"".join(_pb_bytes(12, y) for y in outputs)
    )
    path.write_bytes(_onnx_model(graph, opset=17))


def write_minimal_tokenizer_json(path: Path) -> None:
    vocab = {
        "[PAD]": 0, "[UNK]": 100, "[CLS]": 101, "[SEP]": 102,
        "brand": 10, "topic": 11, "vtuber": 12, "hololive": 13, "gaming": 14,
        "yes": 15, "no": 16, "author": 17, "caption": 18, "clutch": 19,
        "valorant": 20, "shop": 21, "sponsored": 22, "cosplay": 23,
        "play": 24, "##ing": 25, "##er": 26, ":": 27, "|": 28, "@": 29,
    }
    tok = {
        "version": "1.0",
        "model": {
            "type": "WordPiece",
            "unk_token": "[UNK]",
            "continuing_subword_prefix": "##",
            "max_input_chars_per_word": 100,
            "vocab": vocab,
        },
    }
    path.write_text(json.dumps(tok, indent=2), encoding="utf-8")


def _rich_image(size: tuple[int, int] = (360, 720)) -> Image.Image:
    w, h = size
    xs = np.linspace(0, 255, w, dtype=np.uint8)
    ys = np.linspace(0, 255, h, dtype=np.uint8)
    xv, yv = np.meshgrid(xs, ys)
    arr = np.stack((xv, yv, ((xv.astype(np.uint16) + yv.astype(np.uint16)) // 2).astype(np.uint8)), axis=-1)
    return Image.fromarray(arr)


def _setup_synthetic_model_dir(
    tmp_path: Path,
    *,
    text_bias: Sequence[float] = (4.0, -4.0, 3.0),
    vision_bias: Sequence[float] | None = None,
) -> Path:
    mdir = tmp_path / "m1_niche"
    mdir.mkdir(parents=True, exist_ok=True)
    write_synthetic_m1a_onnx(mdir / "m1a_text_int8.onnx", bias=text_bias)
    write_minimal_tokenizer_json(mdir / "tokenizer.json")
    (mdir / "m1a_meta.json").write_text(
        json.dumps({
            "max_length": 128,
            "temperatures": [1.0, 1.0, 1.0],
            "niche_threshold": 0.65,
            "ad_veto_threshold": 0.50,
            "quality_min_threshold": 0.25,
        }),
        encoding="utf-8",
    )

    vb = list(vision_bias) if vision_bias is not None else [5.0] + [-3.0] * (len(VISUAL_CLASSES) - 1)
    write_synthetic_m1b_onnx(mdir / "m1b_vision_int8.onnx", class_bias=vb)
    protos = np.zeros((len(VISUAL_CLASSES), VISUAL_EMBED_DIM), dtype=np.float32)
    protos[:, 0] = 1.0
    np.savez_compressed(mdir / "m1b_class_prototypes.npz", class_names=np.array(VISUAL_CLASSES), prototypes=protos)
    (mdir / "m1b_meta.json").write_text(
        json.dumps({
            "input_size": 224,
            "visual_classes": list(VISUAL_CLASSES),
            "temperature": 1.0,
            "positive_threshold": 0.55,
            "veto_threshold": 0.35,
        }),
        encoding="utf-8",
    )
    return mdir


# ---------------------------------------------------------------------------
# 1. Synthetic-ONNX CPU Inference, Latency & Tokenizer Tests
# ---------------------------------------------------------------------------

def test_synthetic_m1a_text_onnx_cpu_inference_and_latency(tmp_path: Path) -> None:
    mdir = _setup_synthetic_model_dir(tmp_path, text_bias=(4.0, -4.0, 3.0))
    clf = LocalNicheMLClassifier(model_dir=mdir)
    try:
        assert clf.is_text_ready()
        res = clf.score_text(
            brand="vtubers",
            platform="tiktok",
            author="@clipper_test",
            caption="she forgot to mute during stream",
        )
        assert res.available is True
        assert res.matched is True
        assert res.is_ad is False
        assert res.niche_prob > 0.95
        assert res.ad_sponsor_prob < 0.05
        assert res.quality_prob > 0.90
        assert res.reason.startswith("ml_text:niche:")

        # CPU latency benchmark (must stay well under < 10 ms gate)
        lats = []
        for _ in range(25):
            r = clf.score_text(brand="42637bcb", platform="youtube", author="@fpsclip", caption="insane 1v4 clutch")
            lats.append(r.latency_ms)
        assert sorted(lats)[len(lats) // 2] < PROMOTION_GATES["max_text_cpu_p50_ms"]
    finally:
        clf.close()


def test_synthetic_m1b_vision_onnx_multi_brand_latency_and_vetoes(tmp_path: Path) -> None:
    # Bias toward fps_shooter_gameplay (index 1) -> matches Timmy (42637bcb), rejects VTubers (a3fbbea9)!
    fps_bias = [-3.0] * len(VISUAL_CLASSES)
    fps_bias[1] = 5.0
    mdir = _setup_synthetic_model_dir(tmp_path, vision_bias=fps_bias)
    clf = LocalNicheMLClassifier(model_dir=mdir)
    frame = _rich_image((720, 1280))
    try:
        assert clf.is_vision_ready()
        res_timmy = clf.score_frame(frame, brand="42637bcb")
        assert res_timmy.available is True
        assert res_timmy.matched is True
        assert res_timmy.top_class == "fps_shooter_gameplay"
        assert res_timmy.stage == "m1b_vision_hit"
        assert res_timmy.allow_learn_creator is False  # Hard invariant: visual hits NEVER promote handles!
        assert res_timmy.prototype_sim > 0.9

        res_vt = clf.score_frame(frame, brand="a3fbbea9")
        assert res_vt.available is True
        assert res_vt.matched is False
        assert res_vt.allow_learn_creator is False

        # Unseen brand with MCOC keywords -> mobile_fighting_moba_gaming (index 3)
        lats = [clf.score_frame(frame, brand="42637bcb").latency_ms for _ in range(15)]
        assert sorted(lats)[len(lats) // 2] < PROMOTION_GATES["max_vision_cpu_p50_ms"]
    finally:
        clf.close()

    # Cosplay veto test (index 8 = cosplay_live_action) -> vetoed for VTubers AND gaming!
    cos_bias = [-3.0] * len(VISUAL_CLASSES)
    cos_bias[8] = 5.0
    mdir_cos = _setup_synthetic_model_dir(tmp_path / "cos", vision_bias=cos_bias)
    clf_cos = LocalNicheMLClassifier(model_dir=mdir_cos)
    try:
        r_cos = clf_cos.score_frame(frame, brand="a3fbbea9")
        assert r_cos.available is True
        assert r_cos.matched is False
        assert r_cos.stage == "m1b_vision_veto"
        assert "cosplay_live_action" in r_cos.veto_reason
        assert r_cos.allow_learn_creator is False
    finally:
        clf_cos.close()

    # Blank solid-black frame rejected before ONNX runs
    black = Image.new("RGB", (360, 640), (0, 0, 0))
    r_blank = clf.score_frame(black, brand="42637bcb")
    assert r_blank.matched is False
    assert r_blank.stage == "blank"


def test_wordpiece_tokenizer_adapter_subwords_and_pair_format(tmp_path: Path) -> None:
    tok_p = tmp_path / "tokenizer.json"
    write_minimal_tokenizer_json(tok_p)
    tok = _WordPieceTokenizerAdapter(tok_p, max_length=32)
    enc = tok.encode_pair("brand: vtuber", "playing player clutch")
    ids = enc["input_ids"][0].tolist()
    tti = enc["token_type_ids"][0].tolist()
    mask = enc["attention_mask"][0].tolist()
    assert ids[0] == 101  # [CLS]
    assert 102 in ids     # [SEP]
    assert ids[-1] == 102
    assert len(ids) == len(tti) == len(mask)
    assert all(m == 1 for m in mask)
    assert 0 in tti and 1 in tti


# ---------------------------------------------------------------------------
# 2. Hard Domain Safety Invariants & Privacy-Safe Cropping
# ---------------------------------------------------------------------------

def test_hard_safety_invariants_off_limits_own_account_ad_veto_and_crop(tmp_path: Path) -> None:
    # Even with +5 niche bias, OFF_LIMITS (GTA 6), own_account, and ad_sponsor_prob MUST block/veto!
    mdir = _setup_synthetic_model_dir(tmp_path, text_bias=(5.0, 4.0, 3.0))
    clf = LocalNicheMLClassifier(model_dir=mdir)
    try:
        # 1. OFF_LIMITS_BRANDS (GTA 6)
        for bad_brand in ("a71775cde9e44208b00c71b2be00fdce", "a71775cd", "GTA 6 Clips", "gtavi"):
            assert is_off_limits_brand(bad_brand)
            rt = clf.score_text(brand=bad_brand, caption="gta trailer breakdown")
            assert rt.matched is False and rt.blocked == "off_limits_brand"
            rv = clf.score_frame(_rich_image(), brand=bad_brand)
            assert rv.matched is False and rv.blocked == "off_limits_brand"

        # 2. Own account guard
        assert is_own_account("@VtubersClips70", {"vtubersclips70"})
        r_own = clf.score_text(brand="vtubers", author="@vtubersclips70", caption="hololive clip", own_handles={"vtubersclips70"})
        assert r_own.matched is False and r_own.blocked == "own_account"

        # 3. High ad_sponsor_prob vetoes even when niche_prob is high!
        r_ad = clf.score_text(brand="vtubers", author="@shopdeals", caption="hololive merch yellow basket 60% off #tiktokshop")
        assert r_ad.available is True
        assert r_ad.matched is False
        assert r_ad.is_ad is True
        assert r_ad.veto_reason.startswith("ml_ad:")
        assert r_ad.allow_learn_creator is False
    finally:
        clf.close()

    # 4. Privacy-safe SHORT_CROP_BOX in-memory cropping check
    portrait = _rich_image((1000, 2000))
    cropped = crop_video_canvas(portrait, crop_box=SHORT_CROP_BOX, already_cropped=False)
    exp_w = int(round(1000 * SHORT_CROP_BOX[2])) - int(round(1000 * SHORT_CROP_BOX[0]))
    exp_h = int(round(2000 * SHORT_CROP_BOX[3])) - int(round(2000 * SHORT_CROP_BOX[1]))
    assert cropped.size == (exp_w, exp_h)
    assert apply_short_crop_box(portrait).size == (exp_w, exp_h)


# ---------------------------------------------------------------------------
# 3. Opt-In Wiring & Fail-Open Fallback in feed_enrich.py and niche_image.py
# ---------------------------------------------------------------------------

def _tt_sparse_player_elements(author: str = "mysteryclipper", caption: str = "she forgot to mute lol") -> list[Element]:
    pkg = "com.zhiliaoapp.musically"
    return [
        Element(resource_id=f"{pkg}:id/player_view", desc="Video", bounds=(0, 0, 1080, 2150)),
        Element(desc="Like video. 80 likes", bounds=(940, 1300, 1060, 1400), clickable=True),
        Element(resource_id=f"{pkg}:id/title", text=author, bounds=(48, 1720, 460, 1775)),
        Element(resource_id=f"{pkg}:id/desc", text=caption, bounds=(48, 1800, 820, 1890)),
    ]


def test_default_off_and_opt_in_wiring_feed_enrich_and_niche_image(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    unload_ml_niche_classifier()
    monkeypatch.delenv("ROBOTAPP_ML_NICHE", raising=False)
    monkeypatch.delenv("CLIPMAKER_ML_NICHE", raising=False)
    # Missing models dir -> auto-OFF (zero-crash fail-open)
    monkeypatch.setenv("ROBOTAPP_ML_NICHE_MODEL_DIR", str(tmp_path / "absent_models"))

    assert is_ml_niche_enabled() is False
    # Absent models / disabled: niche_image.supports_brand stays VTubers-only
    assert niche_image.supports_brand("vtubers") is True
    assert niche_image.supports_brand("42637bcb") is False

    # Explicit opt-out ROBOTAPP_ML_NICHE=0 stays disabled even when valid models exist
    fps_bias = [-3.0] * len(VISUAL_CLASSES)
    fps_bias[1] = 5.0
    good_dir = _setup_synthetic_model_dir(tmp_path / "good", text_bias=(4.0, -4.0, 3.0), vision_bias=fps_bias)
    monkeypatch.setenv("ROBOTAPP_ML_NICHE_MODEL_DIR", str(good_dir))
    monkeypatch.setenv("ROBOTAPP_ML_NICHE", "0")
    assert is_ml_niche_enabled() is False
    assert niche_image.supports_brand("42637bcb") is False

    els = _tt_sparse_player_elements()
    res_off = feed_enrich.enrich_feed_niche(
        "tiktok",
        None,
        els,
        brand="vtubers",
        creator="mysteryclipper",
        caption="she forgot to mute lol",
        allow_tap_expand=False,
        allow_ocr=False,
        allow_image_check=False,
    )
    assert res_off.reason == ""
    assert res_off.source == "none"

    # Fail-open with ROBOTAPP_ML_NICHE=1 and corrupt ONNX files
    bad_dir = tmp_path / "corrupt"
    bad_dir.mkdir()
    (bad_dir / "m1a_text_int8.onnx").write_bytes(b"NOT_AN_ONNX_MODEL" * 10)
    (bad_dir / "tokenizer.json").write_text("{bad json", encoding="utf-8")
    (bad_dir / "m1b_vision_int8.onnx").write_bytes(b"NOT_AN_ONNX_MODEL" * 10)
    monkeypatch.setenv("ROBOTAPP_ML_NICHE", "1")
    monkeypatch.setenv("ROBOTAPP_ML_NICHE_MODEL_DIR", str(bad_dir))
    unload_ml_niche_classifier()

    res_corrupt = feed_enrich.enrich_feed_niche(
        "tiktok",
        None,
        els,
        brand="vtubers",
        creator="mysteryclipper",
        caption="she forgot to mute lol",
        allow_tap_expand=False,
        allow_ocr=False,
        allow_image_check=False,
    )
    assert res_corrupt.reason == "" and res_corrupt.source == "none"

    # Promoted default ON (env unset) with valid synthetic M1a + M1b models -> rescues caption-sparse text AND supports ALL non-off-limits brands visually!
    monkeypatch.delenv("ROBOTAPP_ML_NICHE", raising=False)
    monkeypatch.setenv("ROBOTAPP_ML_NICHE_MODEL_DIR", str(good_dir))
    unload_ml_niche_classifier()
    assert is_ml_niche_enabled() is True

    res_on = feed_enrich.enrich_feed_niche(
        "tiktok",
        None,
        els,
        brand="vtubers",
        creator="mysteryclipper",
        caption="she forgot to mute lol",
        allow_tap_expand=False,
        allow_ocr=False,
        allow_image_check=False,
    )
    assert res_on.source == "ml_text"
    assert res_on.reason.startswith("ml_text:niche:")

    # Multi-brand visual support activates for Timmy (42637bcb) and G2G (f3a1aa5a), NEVER GTA 6!
    assert niche_image.supports_brand("42637bcb") is True
    assert niche_image.supports_brand("f3a1aa5a") is True
    assert niche_image.supports_brand("a71775cde9e44208b00c71b2be00fdce") is False
    assert niche_image.supports_brand("GTA 6 Clips") is False

    img_clf = niche_image.LocalImageNicheClassifier(model_dir=tmp_path / "empty_legacy")
    assert img_clf.is_ready() is True
    img_res = img_clf.classify_frame(_rich_image((720, 1280)), brand="42637bcb")
    assert img_res.matched is True
    assert img_res.stage == "m1b_vision_hit"
    assert img_res.reason.startswith("image:m1b:fps_shooter_gameplay:")

    # Guard-0 CAPTCHA refusal still raises NonRecoverableStop even when ROBOTAPP_ML_NICHE=1!
    captcha_els = [
        Element(resource_id="android:id/alertTitle", text="Verify you are human", bounds=(100, 600, 980, 700)),
        Element(resource_id="android:id/message", text="Drag the slider to complete the captcha", bounds=(100, 720, 980, 820)),
    ]
    class _GuardScreen:
        def verify(self) -> None:
            pass
    with pytest.raises(NonRecoverableStop):
        niche_image.capture_screen_frame_rgb(
            _GuardScreen(),
            platform="tiktok",
            raw_elements=captcha_els,
        )

    unload_ml_niche_classifier()


# ---------------------------------------------------------------------------
# 4. Data Splits Zero-Leakage & Baseline / Gate Evaluation Tests
# ---------------------------------------------------------------------------

def test_harvest_dataset_builder_zero_leakage_and_unseen_brand_holdout() -> None:
    profiles = load_brand_profiles()
    raw_text = [
        {"platform": "tiktok", "author": f"vt_creator_{i}", "display_name": f"VT {i}", "caption": f"hololive stream clip #{i}", "audio": "", "search_topic": "vtuber", "ocr_text": "", "brand_keys": ("a3fbbea9",), "role": "niche", "source": "unit_test", "clip_id": f"c_{i}"}
        for i in range(40)
    ] + [
        {"platform": "youtube", "author": f"mcoc_creator_{i}", "display_name": f"MCOC {i}", "caption": f"marvel contest of champions battlegrounds fight #{i}", "audio": "", "search_topic": "mcoc", "ocr_text": "", "brand_keys": ("unseen_mcoc_fighting",), "role": "niche", "source": "unit_test", "clip_id": f"u_{i}"}
        for i in range(15)
    ] + [
        {"platform": "instagram", "author": f"cook_{i}", "display_name": f"Chef {i}", "caption": f"garlic pasta cooking recipe step #{i}", "audio": "", "search_topic": "food", "ocr_text": "", "brand_keys": (), "role": "off_niche", "source": "unit_test", "clip_id": f"o_{i}"}
        for i in range(25)
    ]
    raw_vis = [
        {"image_url": f"https://example.com/thumb_{i}.jpg", "local_path": "", "brand_key": "a3fbbea9", "visual_class": "vtuber_avatar", "niche_label": 1, "is_veto": False, "source": "unit_test", "author": f"vt_creator_{i}", "caption_hint": f"vt {i}", "platform": "tiktok", "already_cropped": True}
        for i in range(40)
    ] + [
        {"image_url": f"https://example.com/mcoc_{i}.jpg", "local_path": "", "brand_key": "unseen_mcoc_fighting", "visual_class": "mobile_fighting_moba_gaming", "niche_label": 1, "is_veto": False, "source": "unit_test", "author": f"mcoc_creator_{i}", "caption_hint": f"mcoc {i}", "platform": "youtube", "already_cropped": True}
        for i in range(15)
    ]

    t_splits, v_splits, stats = build_text_and_vision_datasets(
        raw_text, raw_vis, profiles, seed=123, target_min_text_pairs=200, target_min_vision_samples=50
    )
    assert stats["text_leakage_audit"]["passed"] is True
    assert stats["vision_leakage_audit"]["passed"] is True
    assert audit_zero_leakage(t_splits["train"], t_splits["val"], t_splits["frozen_test"])["passed"] is True
    # Unseen brand MUST exist ONLY in frozen_test (0 rows in train or val)
    assert all(r["brand_key"] != "unseen_mcoc_fighting" for r in t_splits["train"] + t_splits["val"])
    assert any(r["brand_key"] == "unseen_mcoc_fighting" for r in t_splits["frozen_test"])


def test_eval_metrics_calibration_and_promotion_gates() -> None:
    m = compute_binary_metrics([1, 1, 0, 0], [1, 0, 0, 0])
    assert m["tp"] == 1 and m["fn"] == 1 and m["tn"] == 2 and m["fp"] == 0
    assert m["fpr"] == 0.0

    # Calibration & threshold selection (pure NumPy, zero SciPy/Torch)
    rng = np.random.default_rng(7)
    y = np.column_stack([rng.integers(0, 2, 120), rng.integers(0, 2, 120), rng.integers(0, 2, 120)]).astype(np.float64)
    logits = (y * 2.0 - 1.0) * 3.0 + rng.normal(0, 0.5, y.shape)
    cal = fit_per_head_temperatures(logits, y)
    assert len(cal["temperatures"]) == 3 and all(0.2 <= t <= 5.5 for t in cal["temperatures"])
    t_vis = fit_multiclass_temperature(rng.normal(0, 1, (40, len(VISUAL_CLASSES))), rng.integers(0, len(VISUAL_CLASSES), 40))
    assert 0.2 <= t_vis <= 5.5

    val_recs = [{"niche_label": int(y[i, 0]), "bucket": "negative_ad" if y[i, 0] == 0 else "positive_standard"} for i in range(len(y))]
    thr = select_precision_first_threshold(1.0 / (1.0 + np.exp(-logits[:, 0])), 1.0 / (1.0 + np.exp(-logits[:, 1])), val_recs)
    assert 0.35 <= thr["niche_threshold"] <= 0.95

    base = {"sparse_and_unseen_slice": {"macro_f1": 0.65}, "off_niche_ad_cosplay_fp_rate": 0.04}
    good_cand = {
        "text": {"sparse_and_unseen_slice": {"macro_f1": 0.85}, "off_niche_ad_cosplay_fp_rate": 0.002, "latency_cpu_ms": {"p50": 5.5}},
        "vision": {"latency_cpu_ms": {"p50": 22.0}},
    }
    verdict = check_promotion_gates(base, good_cand)
    assert verdict["status"] == "PASS"


# ---------------------------------------------------------------------------
# 5. Four Mandatory Colab PyTorch 2.9 / Python 3.13 Fixes, Drive Isolation,
#    Notebook Validation & Bundle Pack/Verify/Unpack Roundtrip
# ---------------------------------------------------------------------------

def test_four_mandatory_colab_fixes_and_drive_isolation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Fix #1: torch.onnx.export passes dynamo=False and falls back on TypeError
    calls: list[dict[str, Any]] = []
    class _FakeOnnx:
        @staticmethod
        def export(model: Any, args: Any, f: str, **kwargs: Any) -> None:
            calls.append(dict(kwargs))
            if "dynamo" in kwargs:
                raise TypeError("unexpected keyword argument 'dynamo'")
    fake_torch = type("_FakeTorch", (), {"onnx": _FakeOnnx})
    monkeypatch.setitem(__import__("sys").modules, "torch", fake_torch)
    export_onnx_legacy_safe(
        object(),
        (object(),),
        tmp_path / "m.onnx",
        input_names=["x"],
        output_names=["y"],
        dynamic_axes={"x": {0: "batch"}},
        opset_version=17,
    )
    assert len(calls) == 2
    assert calls[0]["dynamo"] is False and calls[0]["opset_version"] == 17
    assert "dynamo" not in calls[1] and calls[1]["opset_version"] == 17

    # Fix #2: NVIDIA RTX PRO 6000 / Blackwell (G4 96GB) detected as full bf16 + tf32
    gpu_g4 = detect_gpu_profile(gpu_override="NVIDIA RTX PRO 6000 Blackwell Workstation", vram_override_gb=96.0)
    assert gpu_g4.tier == "G4_96GB"
    assert gpu_g4.supports_bf16 is True
    assert gpu_g4.supports_tf32 is True
    tuning_t = autotune_training_config(gpu_g4, "m1a_text")
    assert tuning_t.use_bf16 is True and tuning_t.use_tf32 is True and tuning_t.batch_size >= 64
    tuning_v = autotune_training_config(gpu_g4, "m1b_vision")
    assert tuning_v.use_bf16 is True and tuning_v.use_tf32 is True

    # Fix #3: Native Rust tokenizer.json backbones ONLY; DeBERTa-v3 rejected for CPU student M1a
    assert validate_student_backbone("bge-small")["hf_id"] == "BAAI/bge-small-en-v1.5"
    assert validate_student_backbone("minilm-l6")["hf_id"] == "sentence-transformers/all-MiniLM-L6-v2"
    with pytest.raises(ValueError, match="DeBERTa-v3"):
        validate_student_backbone("microsoft/deberta-v3-small")

    # Drive isolation: ClipMaker_ML/m1_niche ONLY; forbidden Drive tokens rejected
    for ftok in FORBIDDEN_DRIVE_TOKENS:
        with pytest.raises(ValueError, match="Drive isolation violation"):
            assert_drive_path_isolated(f"/content/drive/MyDrive/{ftok}")
        with pytest.raises(ValueError, match="Drive isolation violation"):
            mount_google_drive("m1_niche", drive_root_subpath=ftok)

    rt = bootstrap_colab_runtime(
        "m1_niche",
        workload="m1a_text",
        workspace_root=tmp_path / "ws" / DRIVE_ROOT_SUBPATH,
        gpu_override="NVIDIA RTX PRO 6000 Blackwell",
        vram_override_gb=96.0,
        verbose=False,
    )
    assert rt.gpu.tier == "G4_96GB"
    assert DRIVE_ROOT_SUBPATH in str(rt.layout.root).replace("\\", "/")


def test_notebook_validation_and_bundle_pack_verify_unpack_roundtrip(tmp_path: Path) -> None:
    # Validate generated committed notebook
    nb_path = Path(__file__).resolve().parents[1] / "ml" / "niche_specialist" / "colab" / NOTEBOOK_FILENAME
    assert nb_path.is_file()
    assert validate_notebook_file(nb_path) == []
    assert validate_notebook_dict(build_m1_notebook()) == []

    # Build miniature repo + dataset tree with frozen_test + secret traps
    fake_repo = tmp_path / "repo"
    (fake_repo / "ml" / "niche_specialist").mkdir(parents=True)
    (fake_repo / "ml" / "niche_specialist" / "hello.py").write_text("X = 1\n", encoding="utf-8")
    (fake_repo / "ml" / "niche_specialist" / "__pycache__").mkdir()
    (fake_repo / "ml" / "niche_specialist" / "__pycache__" / "hello.cpython-313.pyc").write_bytes(b"\x00\x01")
    ds = fake_repo / "data" / "ml" / "niche_specialist"
    (ds / "frozen_test").mkdir(parents=True)
    (ds / "train_text.jsonl").write_text('{"a": 1}\n', encoding="utf-8")
    (ds / "frozen_test" / "frozen_test_text.jsonl").write_text('{"leak": true}\n', encoding="utf-8")
    (ds / ".env").write_text("SECRET=nope\n", encoding="utf-8")

    # Pack strictly excludes frozen_test, __pycache__, and .env
    pack_res = pack_training_bundle(
        fake_repo,
        tmp_path / "dist",
        dataset_dir=ds,
        code_paths=("ml/niche_specialist",),
        version_tag="test_v1",
    )
    ok, errs, manifest = verify_bundle(pack_res.bundle_path)
    assert ok is True, errs
    assert manifest is not None
    packed_paths = {e["path"] for e in manifest["files"]}
    assert "data/ml/niche_specialist/train_text.jsonl" in packed_paths
    assert not any("frozen_test" in p or ".env" in p or "__pycache__" in p for p in packed_paths)
    assert is_blocked_path("data/ml/niche_specialist/frozen_test/frozen_test_text.jsonl")[0] is True

    # Fix #4: Unpacked directory containing runtime __pycache__/*.pyc MUST STILL PASS verify_bundle!
    unpacked_dir = tmp_path / "unpacked_bundle"
    with zipfile.ZipFile(pack_res.bundle_path, "r") as zf:
        zf.extractall(unpacked_dir)
    pyc_dir = unpacked_dir / "ml" / "niche_specialist" / "__pycache__"
    pyc_dir.mkdir(parents=True, exist_ok=True)
    (pyc_dir / "hello.cpython-313.pyc").write_bytes(b"bytecode")
    ok_dir, errs_dir, _ = verify_bundle(unpacked_dir)
    assert ok_dir is True, f"Runtime __pycache__/*.pyc should be ignored on unpacked dir verify: {errs_dir}"

    # Adding a leaked frozen_test file inside unpacked dir MUST FAIL verify_bundle!
    (unpacked_dir / "frozen_test_text.jsonl").write_text("{}", encoding="utf-8")
    ok_leak, errs_leak, _ = verify_bundle(unpacked_dir)
    assert ok_leak is False and any("frozen_test" in e for e in errs_leak)

    # Unpack trained Colab export zip -> SHA-256 verification + real ONNXRuntime CPU smoke load!
    export_src = _setup_synthetic_model_dir(tmp_path / "colab_export")
    export_files = [p for p in sorted(export_src.iterdir()) if p.is_file()]
    write_sha256_manifest(export_src, export_files, export_src / "export_manifest.json")
    export_zip = tmp_path / "m1_niche_export_test.zip"
    with zipfile.ZipFile(export_zip, "w") as zf:
        for p in sorted(export_src.iterdir()):
            zf.write(p, arcname=p.name)

    unpack_res = unpack_trained_artifacts(export_zip, tmp_path / "models", specialist="m1_niche")
    assert unpack_res.manifest_verified is True
    assert set(unpack_res.onnx_verified) == {"m1a_text_int8.onnx", "m1b_vision_int8.onnx"}
    assert (tmp_path / "models" / "MODELS_MANIFEST.json").is_file()


# ---------------------------------------------------------------------------
# 6. Round-2 Upgrades: minilm-l6 Defaults, Asymmetric Weights, Brand-Grouped
#    Calibration, Balanced 12-Class Vision Eval, Batch Runtime & R2 Dataset
# ---------------------------------------------------------------------------

def test_r2_m1a_defaults_weights_topic_strip_and_precision_calibration() -> None:
    assert M1A_DEFAULT_BACKBONE == "minilm-l6"
    assert M1A_DEFAULT_MAX_LENGTH == 160
    assert validate_student_backbone("")["hf_id"] == "sentence-transformers/all-MiniLM-L6-v2"

    args = build_m1a_arg_parser().parse_args(["--train-file", "t.jsonl", "--val-file", "v.jsonl", "--output-dir", "out"])
    assert args.backbone == "minilm-l6"
    assert args.max_length == 160
    assert args.veto_fp_weight == 4.0
    assert args.cross_brand_fp_weight == 2.5
    assert args.focal_gamma == 1.5
    assert args.hnm_epochs == 2
    assert args.min_threshold == 0.55
    assert args.target_veto_fpr == 0.002
    assert args.max_cross_brand_fpr == 0.04

    stripped = strip_topic_segment("platform: tiktok | author: @a | caption: hi | topic: VALORANT | ocr: 1v4")
    assert "| topic:" not in stripped and "ocr: 1v4" in stripped

    rng = __import__("random").Random(11)
    aug = augment_brand_summary(
        "brand: Timmy Clips | topic: FPS | gaming: yes | creators: Timmy, Jynxzi | keywords: valorant, tarkov, siege, apex, cs2",
        rng,
        prob=1.0,
    )
    assert "keywords:" in aug and "topic: FPS" in aug

    assert compute_sample_niche_weight({"niche_label": 1, "bucket": "positive_standard"}) == 1.0
    assert compute_sample_niche_weight({"niche_label": 0, "bucket": "negative_ad"}) == 4.0
    assert compute_sample_niche_weight({"niche_label": 0, "bucket": "negative_cosplay"}) == 4.0
    assert compute_sample_niche_weight({"niche_label": 0, "bucket": "negative_off_niche"}) == 4.0
    assert compute_sample_niche_weight({"niche_label": 0, "bucket": "negative_cross_brand"}) == 2.5

    # Brand-grouped precision-first calibration:
    # Known val looks easy at 0.55, but brand-holdout has a veto FP at 0.62 and cross-brand FPs up to 0.72 -> must pick >= 0.75!
    val_recs = (
        [{"niche_label": 1, "bucket": "positive_standard"} for _ in range(50)]
        + [{"niche_label": 0, "bucket": "negative_off_niche"} for _ in range(50)]
        + [{"niche_label": 0, "bucket": "negative_cross_brand"} for _ in range(50)]
    )
    val_np = np.array([0.90] * 50 + [0.10] * 50 + [0.15] * 50)
    val_ad = np.zeros(150)

    bh_recs = (
        [{"niche_label": 1, "bucket": "positive_standard", "is_brand_holdout": True} for _ in range(40)]
        + [{"niche_label": 0, "bucket": "negative_cosplay", "is_brand_holdout": True} for _ in range(40)]
        + [{"niche_label": 0, "bucket": "negative_cross_brand", "is_brand_holdout": True} for _ in range(40)]
    )
    bh_np = np.array([0.88] * 40 + [0.62] + [0.10] * 39 + [0.72] * 5 + [0.20] * 35)
    bh_ad = np.zeros(120)

    thr = select_precision_first_threshold(
        val_np,
        val_ad,
        val_recs,
        min_threshold=0.35,  # Must still be clamped to >= 0.55!
        max_veto_fp_rate=0.002,
        max_cross_brand_fp_rate=0.04,
        brand_holdout_probs=(bh_np, bh_ad),
        brand_holdout_records=bh_recs,
    )
    assert thr["niche_threshold"] >= 0.73
    assert thr["effective_veto_fpr"] == 0.0
    assert thr["effective_cross_brand_fpr"] <= 0.04
    assert thr["meets_all_calibration_gates"] is True
    sweep_thrs = [r["threshold"] for r in thr["threshold_sweep"]]
    assert sweep_thrs[0] == 0.55 and sweep_thrs[-1] == 0.92
    assert all("brand_holdout_veto_fpr" in r for r in thr["threshold_sweep"])


def test_r2_m1b_vision_helpers_and_balanced_12class_eval(tmp_path: Path) -> None:
    vargs = build_m1b_arg_parser().parse_args(
        ["--train-file", "t.jsonl", "--val-file", "v.jsonl", "--cache-dir", "c", "--output-dir", "o"]
    )
    assert vargs.epochs == 20 and vargs.class_balanced_sampler is True

    cw = compute_effective_class_weights([0] * 100 + [1] * 10 + [2] * 1, num_classes=4)
    assert len(cw) == 4 and cw[2] > cw[0]
    sw = compute_sampler_weights([0] * 100 + [1] * 4)
    assert sw[-1] > sw[0]

    mc = compute_vision_multiclass_metrics([0, 0, 1, 2], [0, 1, 1, 2])
    assert mc["accuracy"] == 0.75 and mc["present_classes"] == 3

    probs = np.zeros((4, len(VISUAL_CLASSES)), dtype=np.float64)
    probs[0, 0] = 0.92  # vtuber_avatar -> positive for a3fbbea9
    probs[1, 1] = 0.90  # fps_shooter_gameplay -> positive for 42637bcb
    probs[2, 8] = 0.85  # cosplay_live_action -> veto
    probs[3, 9] = 0.88  # tiktok_shop_product_ad -> veto
    vrows_cal = [
        {"brand_key": "a3fbbea9", "niche_label": 1, "is_veto": False},
        {"brand_key": "42637bcb", "niche_label": 1, "is_veto": False},
        {"brand_key": "a3fbbea9", "niche_label": 0, "is_veto": True},
        {"brand_key": "42637bcb", "niche_label": 0, "is_veto": True},
    ]
    vcal = calibrate_vision_thresholds(probs, vrows_cal)
    assert vcal["val_veto_fpr"] == 0.0 and vcal["val_binary_f1"] == 1.0

    # Regression test for Round-1 80/80 negative local eval bug!
    # Put 50 negatives FIRST, then 15 positives (across 2 brands/classes) AFTER.
    img_dir = tmp_path / "imgs"
    img_dir.mkdir()
    neg_img = img_dir / "neg.png"
    pos_img = img_dir / "pos.png"
    Image.new("RGB", (224, 224), (5, 5, 5)).save(neg_img)
    _rich_image((320, 320)).save(pos_img)

    vision_rows = (
        [{"sample_id": f"n{i}", "local_path": str(neg_img), "brand_key": "a3fbbea9", "visual_class": "blank_text_screen_or_ui", "niche_label": 0, "already_cropped": True} for i in range(50)]
        + [{"sample_id": f"p{i}", "local_path": str(pos_img), "brand_key": "42637bcb", "visual_class": "fps_shooter_gameplay", "niche_label": 1, "already_cropped": True} for i in range(12)]
        + [{"sample_id": f"s{i}", "local_path": str(pos_img), "brand_key": "f3a1aa5a", "visual_class": "sports_debate_highlights", "niche_label": 1, "already_cropped": True} for i in range(3)]
    )
    balanced = select_balanced_local_vision_rows(vision_rows, max_local_frames=20)
    assert len(balanced) == 20
    assert sum(1 for r in balanced if r["niche_label"] == 1) == 10
    assert sum(1 for r in balanced if r["niche_label"] == 0) == 10
    assert any(r["brand_key"] == "f3a1aa5a" for r in balanced)

    # Full evaluate_ml_candidate returns balanced local pos/neg + 12-class metrics + text bucket breakdown
    fps_bias = [-3.0] * len(VISUAL_CLASSES)
    fps_bias[1] = 5.0
    mdir = _setup_synthetic_model_dir(tmp_path / "eval_m1", text_bias=(4.0, -4.0, 3.0), vision_bias=fps_bias)
    text_rows = [
        {"brand_key": "42637bcb", "brand_summary": "brand: Timmy", "platform": "tiktok", "author": "a", "display_name": "", "caption": "clutch", "audio": "", "ocr_text": "", "niche_label": 1, "bucket": "positive_sparse", "is_caption_sparse": True, "is_unseen_brand": False},
        {"brand_key": "a3fbbea9", "brand_summary": "brand: vtubers", "platform": "tiktok", "author": "b", "display_name": "", "caption": "valorant clip", "audio": "", "ocr_text": "", "niche_label": 0, "bucket": "negative_cross_brand", "is_caption_sparse": False, "is_unseen_brand": False},
        {"brand_key": "a3fbbea9", "brand_summary": "brand: vtubers", "platform": "tiktok", "author": "c", "display_name": "", "caption": "cosplay wig", "audio": "", "ocr_text": "", "niche_label": 0, "bucket": "negative_cosplay", "is_caption_sparse": False, "is_unseen_brand": False},
    ]
    cand = evaluate_ml_candidate(text_rows, vision_rows, model_dir=mdir, max_local_frames=20)
    assert cand is not None and cand["text"] is not None and cand["vision"] is not None
    assert "negative_cross_brand" in cand["text"]["by_bucket"]
    assert "cross_brand_fp_rate" in cand["text"]
    assert cand["vision"]["local_pos_count"] == 10 and cand["vision"]["local_neg_count"] == 10
    assert cand["vision"]["multiclass_12"]["total_classes"] == len(VISUAL_CLASSES)
    assert len(cand["vision"]["multiclass_12"]["per_class"]) == len(VISUAL_CLASSES)
    mc12 = compute_multiclass_metrics(["vtuber_avatar", "cosplay_live_action"], ["vtuber_avatar", "cosplay_live_action"])
    assert mc12["accuracy"] == 1.0 and mc12["total_classes"] == len(VISUAL_CLASSES)


def test_r2_dynamic_batch_inference_and_safety_invariants(tmp_path: Path) -> None:
    mdir = _setup_synthetic_model_dir(tmp_path / "batch_m1", text_bias=(4.0, -4.0, 3.0))
    clf = LocalNicheMLClassifier(model_dir=mdir)
    try:
        batch_res = clf.score_text_batch(
            [
                {"brand": "vtubers", "author": "@clipper1", "caption": "she forgot to mute"},
                {"brand": "GTA 6 Clips", "author": "@gtaleak", "caption": "gta 6 trailer"},
                {"brand": "vtubers", "author": "@myownbrand", "caption": "hololive clip"},
                {"brand": "42637bcb", "author": "@fpsfan", "caption": "crazy 1v5 valorant extraction clutch with pistol only"},
            ],
            own_handles={"myownbrand"},
        )
        assert len(batch_res) == 4
        assert batch_res[0].available is True and batch_res[0].matched is True and batch_res[0].allow_learn_creator is False
        assert batch_res[1].matched is False and batch_res[1].blocked == "off_limits_brand"
        assert batch_res[2].matched is False and batch_res[2].blocked == "own_account"
        assert batch_res[3].available is True and batch_res[3].matched is True
    finally:
        clf.close()


def test_r2_dataset_enhancement_zero_leakage_and_immutable_frozen_test(tmp_path: Path) -> None:
    profiles = load_brand_profiles()
    raw_text = (
        [{"platform": "tiktok", "author": f"vt_{i}", "display_name": "", "caption": f"hololive live2d stream clip {i} #vtuber", "audio": "", "search_topic": "VTubers", "ocr_text": "", "brand_keys": ("a3fbbea9",), "role": "niche", "source": "unit", "clip_id": f"vt_{i}"} for i in range(25)]
        + [{"platform": "tiktok", "author": f"fps_{i}", "display_name": "", "caption": f"valorant ace 1v4 ranked clutch {i} #valorant", "audio": "", "search_topic": "VALORANT", "ocr_text": "", "brand_keys": ("42637bcb",), "role": "niche", "source": "unit", "clip_id": f"fps_{i}"} for i in range(25)]
        + [{"platform": "tiktok", "author": f"moba_{i}", "display_name": "", "caption": f"mobile legends savage mythic rank {i} #mlbb", "audio": "", "search_topic": "Mobile Legends", "ocr_text": "", "brand_keys": ("mobile_moba",), "role": "niche", "source": "unit", "clip_id": f"moba_{i}"} for i in range(25)]
        + [{"platform": "youtube", "author": f"mcoc_{i}", "display_name": "", "caption": f"mcoc battlegrounds fight {i} #mcoc", "audio": "", "search_topic": "MCOC", "ocr_text": "", "brand_keys": ("unseen_mcoc_fighting",), "role": "niche", "source": "unit", "clip_id": f"mcoc_{i}"} for i in range(12)]
        + [{"platform": "instagram", "author": f"food_{i}", "display_name": "", "caption": f"garlic salmon recipe cooking dinner {i} #cooking", "audio": "", "search_topic": "Food & Drink", "ocr_text": "", "brand_keys": (), "role": "off_niche", "source": "unit", "clip_id": f"food_{i}"} for i in range(15)]
    )
    raw_vis = [
        {"image_url": f"https://example.com/v_{i}.jpg", "local_path": "", "brand_key": "a3fbbea9", "visual_class": "vtuber_avatar", "niche_label": 1, "is_veto": False, "source": "unit", "author": f"vt_{i}", "caption_hint": f"vt {i}", "platform": "tiktok", "already_cropped": True}
        for i in range(25)
    ]
    t_splits, v_splits, stats = build_text_and_vision_datasets(
        raw_text, raw_vis, profiles, seed=99, target_min_text_pairs=120, target_min_vision_samples=20
    )
    ds_dir = tmp_path / "ds_r2"
    write_harvest_outputs(ds_dir, t_splits, v_splits, stats)
    frozen_before = (ds_dir / "frozen_test" / "frozen_test_text.jsonl").read_bytes()

    r2_stats = enhance_r2_train_val_splits(
        data_dir=ds_dir,
        seed=20261218,
        holdout_brands=("mobile_moba", "open_world_sandbox"),
        ad_count=40,
        cosplay_count=30,
        off_niche_count=40,
    )
    assert (ds_dir / "frozen_test" / "frozen_test_text.jsonl").read_bytes() == frozen_before
    assert r2_stats["text_leakage_audit"]["passed"] is True
    assert r2_stats["brand_holdout_leakage_audit"]["passed"] is True
    assert (ds_dir / "val_brand_holdout_text.jsonl").is_file()

    tr_r2 = [json.loads(l) for l in (ds_dir / "train_text.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    bh_r2 = [json.loads(l) for l in (ds_dir / "val_brand_holdout_text.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    assert all(r["brand_key"] not in ("mobile_moba", "open_world_sandbox") for r in tr_r2)
    assert all("| topic:" not in r["item_text"].lower() for r in tr_r2)
    assert any(r["bucket"] == "negative_cross_brand" and r["is_caption_sparse"] for r in tr_r2)
    assert any(r["brand_key"] == "mobile_moba" and r["niche_label"] == 1 for r in bh_r2)
    assert any(r["bucket"] == "negative_cross_brand" for r in bh_r2)

"""Offline unit, safety-invariant, Colab-pipeline, and synthetic-ONNX CPU latency tests for Specialist M2.

Zero ADB calls, zero GUI windows, zero PyTorch/ONNX pip deps required locally (builds valid
opset-17 ONNX protobuf binaries directly and executes them via `onnxruntime.InferenceSession`).
"""

from __future__ import annotations

import json
import statistics
import struct
import time
import zipfile
from pathlib import Path
from typing import Sequence

import numpy as np
import pytest
from PIL import Image

from ml.screen_guard.colab.env_bootstrap import (
    DEFAULT_DRIVE_ROOT_NAME,
    autotune_training_config,
    detect_gpu_profile,
    mount_google_drive,
    write_sha256_manifest,
)
from ml.screen_guard.colab.generate_notebook import NOTEBOOK_FILENAME, validate_notebook_file
from ml.screen_guard.colab.package_bundle import (
    is_blocked_path,
    pack_training_bundle,
    unpack_trained_artifacts,
    verify_bundle,
)
from ml.screen_guard.colab.public_datasets import (
    apply_visual_domain_randomization,
    generate_synthetic_visual_augmentations,
    render_rotation_captcha_overlay,
    render_webview_captcha_overlay,
)
from ml.screen_guard.colab.train_tree_guard import (
    STUDENT_BACKBONES,
    calibrate_guard0_hazard_threshold,
    compute_effective_class_weights,
    compute_tree_loss_weights,
    compute_tree_sampler_weights,
    fit_temperature_scaling,
    validate_student_backbone,
)
from ml.screen_guard.colab.train_vision_guard import (
    compute_balanced_sample_weights,
    compute_real_dominant_sample_weights,
    fit_vision_class_calibration,
)
from ml.screen_guard.eval import PROMOTION_GATES, compute_multiclass_metrics, run_benchmark
from ml.screen_guard.synth import generate_m2a_programmatic_split, generate_real_template_augmentations
from robotapp import popups, recovery, screen_guard_ml
from robotapp.adb import Battery
from robotapp.fake import FakePhone, FakeScreen, fake_guard
from robotapp.recovery import RecoveryContext, RecoveryEngine, Step, detect_non_recoverable
from robotapp.screen_guard_ml import (
    DENY_WORDS,
    GUARD0_LABELS,
    HARD_DENY_WORDS,
    POPUP_ACTION_LABELS,
    SCREEN_STATE_LABELS,
    VISUAL_STATE_LABELS,
    ScreenGuardConfig,
    ScreenGuardML,
    WordPieceTokenizer,
    fuse_guard0_decision,
    is_hard_denied_button,
    preprocess_frame_for_m2b,
    safe_popup_recommendation,
    scrub_pii_text,
    serialize_dom,
    serialize_elements,
)
from robotapp.ui import Element
from robotapp.vision_screen import VisionScreen


# ---------------------------------------------------------------------------
# Pure-Python Minimal Valid ONNX Opset-17 Protobuf Writer (zero `onnx` dep)
# ---------------------------------------------------------------------------


def _pb_varint(n: int) -> bytes:
    out = bytearray()
    n = int(n) & 0xFFFFFFFFFFFFFFFF
    while True:
        b = n & 0x7F
        n >>= 7
        if n:
            out.append(b | 0x80)
        else:
            out.append(b)
            break
    return bytes(out)


def _pb_key(field_num: int, wire_type: int) -> bytes:
    return _pb_varint((field_num << 3) | wire_type)


def _pb_int(field_num: int, val: int) -> bytes:
    return _pb_key(field_num, 0) + _pb_varint(val)


def _pb_bytes(field_num: int, data: bytes) -> bytes:
    return _pb_key(field_num, 2) + _pb_varint(len(data)) + data


def _pb_str(field_num: int, text: str) -> bytes:
    return _pb_bytes(field_num, text.encode("utf-8"))


def _onnx_dim(dim: int | str) -> bytes:
    if isinstance(dim, int):
        return _pb_int(1, dim)
    return _pb_str(2, dim)


def _onnx_value_info(name: str, elem_type: int, dims: Sequence[int | str]) -> bytes:
    shape = b"".join(_pb_bytes(1, _onnx_dim(d)) for d in dims)
    tensor_type = _pb_int(1, elem_type) + _pb_bytes(2, shape)
    type_proto = _pb_bytes(1, tensor_type)
    return _pb_str(1, name) + _pb_bytes(2, type_proto)


def _onnx_float_tensor(name: str, values: Sequence[float], dims: Sequence[int]) -> bytes:
    raw = struct.pack(f"<{len(values)}f", *[float(v) for v in values])
    return (
        b"".join(_pb_int(1, d) for d in dims)
        + _pb_int(2, 1)  # FLOAT
        + _pb_str(8, name)
        + _pb_bytes(9, raw)
    )


def _onnx_int64_tensor(name: str, values: Sequence[int], dims: Sequence[int]) -> bytes:
    raw = struct.pack(f"<{len(values)}q", *[int(v) for v in values])
    return (
        b"".join(_pb_int(1, d) for d in dims)
        + _pb_int(2, 7)  # INT64
        + _pb_str(8, name)
        + _pb_bytes(9, raw)
    )


def _onnx_attr_int(name: str, val: int) -> bytes:
    return _pb_str(1, name) + _pb_int(3, val) + _pb_int(20, 2)  # AttributeProto.INT = 2


def _onnx_attr_ints(name: str, vals: Sequence[int]) -> bytes:
    return _pb_str(1, name) + b"".join(_pb_int(7, v) for v in vals) + _pb_int(20, 7)  # AttributeProto.INTS = 7


def _onnx_node(
    op_type: str,
    inputs: Sequence[str],
    outputs: Sequence[str],
    attrs: Sequence[bytes] = (),
) -> bytes:
    return (
        b"".join(_pb_str(1, i) for i in inputs)
        + b"".join(_pb_str(2, o) for o in outputs)
        + _pb_str(4, op_type)
        + b"".join(_pb_bytes(5, a) for a in attrs)
    )


def _write_synthetic_m2a_onnx(
    path: Path,
    *,
    guard0_logits: Sequence[float],
    screen_state_logits: Sequence[float],
    popup_action_logits: Sequence[float],
) -> None:
    """Write a valid opset-17 3-head ONNX model taking (input_ids, attention_mask) -> 3 logit heads."""
    assert len(guard0_logits) == len(GUARD0_LABELS)
    assert len(screen_state_logits) == len(SCREEN_STATE_LABELS)
    assert len(popup_action_logits) == len(POPUP_ACTION_LABELS)

    inits = [
        _onnx_float_tensor("zero_scale", [0.0], [1]),
        _onnx_float_tensor("b_g0", guard0_logits, [1, len(GUARD0_LABELS)]),
        _onnx_float_tensor("b_st", screen_state_logits, [1, len(SCREEN_STATE_LABELS)]),
        _onnx_float_tensor("b_pa", popup_action_logits, [1, len(POPUP_ACTION_LABELS)]),
    ]
    nodes = [
        _onnx_node("Add", ["input_ids", "attention_mask"], ["ids_sum"]),
        _onnx_node("Cast", ["ids_sum"], ["ids_f"], [_onnx_attr_int("to", 1)]),
        _onnx_node("ReduceMean", ["ids_f"], ["pooled"], [_onnx_attr_ints("axes", [1]), _onnx_attr_int("keepdims", 1)]),
        _onnx_node("Mul", ["pooled", "zero_scale"], ["base_zero"]),
        _onnx_node("Add", ["base_zero", "b_g0"], ["guard0_logits"]),
        _onnx_node("Add", ["base_zero", "b_st"], ["screen_state_logits"]),
        _onnx_node("Add", ["base_zero", "b_pa"], ["popup_action_logits"]),
    ]
    inputs = [
        _onnx_value_info("input_ids", 7, ["batch", "seq"]),
        _onnx_value_info("attention_mask", 7, ["batch", "seq"]),
    ]
    outputs = [
        _onnx_value_info("guard0_logits", 1, ["batch", len(GUARD0_LABELS)]),
        _onnx_value_info("screen_state_logits", 1, ["batch", len(SCREEN_STATE_LABELS)]),
        _onnx_value_info("popup_action_logits", 1, ["batch", len(POPUP_ACTION_LABELS)]),
    ]
    graph = (
        b"".join(_pb_bytes(1, n) for n in nodes)
        + _pb_str(2, "m2a_synthetic")
        + b"".join(_pb_bytes(5, i) for i in inits)
        + b"".join(_pb_bytes(11, x) for x in inputs)
        + b"".join(_pb_bytes(12, y) for y in outputs)
    )
    opset = _pb_str(1, "") + _pb_int(2, 17)
    model = _pb_int(1, 8) + _pb_bytes(7, graph) + _pb_bytes(8, opset)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(model)


def _write_synthetic_m2b_onnx(path: Path, *, visual_logits: Sequence[float]) -> None:
    """Write a valid opset-17 visual ONNX model taking pixel_values [B,3,224,224] -> logits [B,5]."""
    assert len(visual_logits) == len(VISUAL_STATE_LABELS)
    inits = [
        _onnx_float_tensor("zero_scale", [0.0], [1]),
        _onnx_float_tensor("b_vis", visual_logits, [1, len(VISUAL_STATE_LABELS)]),
    ]
    nodes = [
        _onnx_node("GlobalAveragePool", ["pixel_values"], ["gap"]),
        _onnx_node("Flatten", ["gap"], ["flat"], [_onnx_attr_int("axis", 1)]),
        _onnx_node("ReduceMean", ["flat"], ["pooled"], [_onnx_attr_ints("axes", [1]), _onnx_attr_int("keepdims", 1)]),
        _onnx_node("Mul", ["pooled", "zero_scale"], ["base_zero"]),
        _onnx_node("Add", ["base_zero", "b_vis"], ["logits"]),
    ]
    inputs = [_onnx_value_info("pixel_values", 1, ["batch", 3, 224, 224])]
    outputs = [_onnx_value_info("logits", 1, ["batch", len(VISUAL_STATE_LABELS)])]
    graph = (
        b"".join(_pb_bytes(1, n) for n in nodes)
        + _pb_str(2, "m2b_synthetic")
        + b"".join(_pb_bytes(5, i) for i in inits)
        + b"".join(_pb_bytes(11, x) for x in inputs)
        + b"".join(_pb_bytes(12, y) for y in outputs)
    )
    opset = _pb_str(1, "") + _pb_int(2, 17)
    model = _pb_int(1, 8) + _pb_bytes(7, graph) + _pb_bytes(8, opset)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(model)


def _write_minimal_tokenizer_json(path: Path) -> None:
    vocab_words = [
        "[PAD]", "[UNK]", "[CLS]", "[SEP]",
        "plat", "tiktok", "instagram", "youtube", "src", "u2", "dom", "vision",
        "flags", "active", "player", "modal", "container", "content", "btn", "ui",
        "puzzle", "verify", "human", "captcha", "slider", "password", "code", "login",
        "home", "profile", "post", "share", "cancel", "wait", "not", "now",
        "##s", "##ing", "##ed", "=", ":", "[", "]", "|", ",", "/", "_", "-",
    ]
    vocab = {w: idx for idx, w in enumerate(vocab_words)}
    payload = {
        "version": "1.0",
        "normalizer": {"type": "BertNormalizer", "lowercase": True},
        "model": {"type": "WordPiece", "unk_token": "[UNK]", "continuing_subword_prefix": "##", "vocab": vocab},
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload), encoding="utf-8")


def _install_synthetic_models(
    model_dir: Path,
    *,
    guard0_logits: Sequence[float] = (6.0, -2.0, -2.0, -2.0, -2.0, -2.0),
    screen_state_logits: Sequence[float] | None = None,
    popup_action_logits: Sequence[float] = (5.0, -2.0, -2.0, -2.0),
    visual_logits: Sequence[float] | None = (6.0, -2.0, -2.0, -2.0, -2.0),
) -> Path:
    model_dir.mkdir(parents=True, exist_ok=True)
    st_logits = list(screen_state_logits) if screen_state_logits is not None else [6.0] + [-2.0] * (len(SCREEN_STATE_LABELS) - 1)
    _write_minimal_tokenizer_json(model_dir / "tokenizer.json")
    _write_synthetic_m2a_onnx(
        model_dir / "m2a_tree_int8.onnx",
        guard0_logits=guard0_logits,
        screen_state_logits=st_logits,
        popup_action_logits=popup_action_logits,
    )
    (model_dir / "m2a_meta.json").write_text(
        json.dumps({"max_length": 192, "temperatures": {"guard0": 1.0, "screen_state": 1.0, "popup_action": 1.0}}),
        encoding="utf-8",
    )
    if visual_logits is not None:
        _write_synthetic_m2b_onnx(model_dir / "m2b_vision_int8.onnx", visual_logits=visual_logits)
        (model_dir / "m2b_meta.json").write_text(
            json.dumps({"image_size": 224, "temperature": 1.0}),
            encoding="utf-8",
        )
    return model_dir


# ---------------------------------------------------------------------------
# 1. Schema, PII Scrubbing, Serializer & WordPiece Tests
# ---------------------------------------------------------------------------


def test_schema_and_hard_deny_sync_with_popups() -> None:
    assert len(GUARD0_LABELS) == 6
    assert len(SCREEN_STATE_LABELS) == 14
    assert len(POPUP_ACTION_LABELS) == 4
    assert len(VISUAL_STATE_LABELS) == 5
    assert set(HARD_DENY_WORDS) == set(popups.HARD_DENY_WORDS)
    assert set(DENY_WORDS) == set(popups.DENY_WORDS)


def test_pii_scrubber_redacts_secrets_emails_phones_ips_and_paths() -> None:
    raw = (
        "Contact user.name@example.com or +62 812-3456-7890 from 192.168.1.42 "
        r"at C:\Users\alice\secret.txt with token sk-abc12345678901234567890"
    )
    cleaned = scrub_pii_text(raw)
    assert "user.name@example.com" not in cleaned and "<EMAIL>" in cleaned
    assert "812-3456-7890" not in cleaned and "<PHONE>" in cleaned
    assert "192.168.1.42" not in cleaned and "<IP>" in cleaned
    assert r"C:\Users\alice" not in cleaned and "<USER_PATH>" in cleaned
    assert "sk-abc12345678901234567890" not in cleaned and "<TOKEN>" in cleaned


def test_dual_serializer_separates_caption_content_from_modal_containers() -> None:
    caption_tree = [
        Element(resource_id="com.zhiliaoapp.musically:id/view_pager", package="com.zhiliaoapp.musically"),
        Element(text="Hatsune Miku mystery puzzle collection", resource_id="com.zhiliaoapp.musically:id/desc", package="com.zhiliaoapp.musically"),
        Element(text="Home", clickable=True, bounds=(0, 2240, 200, 2360), package="com.zhiliaoapp.musically"),
    ]
    summary, feats = serialize_elements(caption_tree, platform="tiktok")
    assert feats.active_player is True
    assert feats.modal_container is False
    assert "[CONTENT]" in summary and "puzzle" in feats.content_text.lower()
    assert "[MODAL]" not in summary

    modal_tree = [
        Element(resource_id="com.zhiliaoapp.musically:id/captcha_webview", package="com.zhiliaoapp.musically"),
        Element(text="Drag the slider to verify", resource_id="android:id/alertTitle", package="com.zhiliaoapp.musically"),
    ]
    m_summary, m_feats = serialize_elements(modal_tree, platform="tiktok")
    assert m_feats.modal_container is True
    assert "[MODAL]" in m_summary

    # Chameleon browser DOM dict input
    dom = {
        "platform": "tiktok",
        "url": "https://www.tiktok.com/foryou?token=secret123",
        "active_player": True,
        "nodes": [
            {"tag": "div", "container": "caption", "text": "Insane puzzle game clutch #puzzle"},
            {"tag": "button", "role": "button", "text": "Like", "clickable": True},
        ],
    }
    d_summary, d_feats = serialize_dom(dom)
    assert d_feats.source == "dom"
    assert d_feats.modal_container is False
    assert "token=secret123" not in d_summary
    assert "[CONTENT]" in d_summary and "puzzle" in d_feats.content_text.lower()


def test_wordpiece_tokenizer_reads_rust_tokenizer_json(tmp_path: Path) -> None:
    tok_p = tmp_path / "tokenizer.json"
    _write_minimal_tokenizer_json(tok_p)
    tok = WordPieceTokenizer.from_file(tok_p)
    enc = tok.encode("[PLAT=tiktok] puzzles verifying", max_length=32)
    assert enc["input_ids"].dtype == np.int64
    assert enc["input_ids"].shape == enc["attention_mask"].shape
    assert enc["input_ids"][0, 0] == tok.cls_id
    assert enc["input_ids"][0, -1] == tok.sep_id
    assert enc["input_ids"].shape[1] <= 32


# ---------------------------------------------------------------------------
# 2. Synthetic ONNX Runtime Execution & < 16 ms Combined CPU Latency
# ---------------------------------------------------------------------------


def test_synthetic_onnx_m2a_m2b_dual_modality_and_cpu_latency_under_16ms(tmp_path: Path) -> None:
    mdir = _install_synthetic_models(tmp_path / "m2_models")
    engine = ScreenGuardML(model_dir=mdir, intra_op_threads=2)
    assert engine.available is True
    assert engine.has_tree_model is True
    assert engine.has_vision_model is True

    els = [
        Element(resource_id="com.zhiliaoapp.musically:id/view_pager", package="com.zhiliaoapp.musically"),
        Element(text="For You", clickable=True, bounds=(480, 100, 680, 170), package="com.zhiliaoapp.musically"),
    ]
    frame = np.full((640, 360, 3), 80, dtype=np.uint8)

    # Warmup
    ass0 = engine.assess(els, frame=frame, bgr=True, platform="tiktok")
    assert ass0.available is True
    assert ass0.guard0_hazard_kind is None
    assert ass0.screen_state == "feed_home"
    assert ass0.vision is not None and ass0.vision.visual_label == "normal_app_ui"

    # Also verify browser DOM input works seamlessly
    dom_ass = engine.assess({"platform": "instagram", "url": "https://www.instagram.com/reels/", "body_text": "Reels"}, frame=frame)
    assert dom_ass.available is True
    assert dom_ass.structural.source == "dom"

    # Measure combined CPU p50 latency across 25 calls (target < 16.0 ms)
    latencies: list[float] = []
    for _ in range(25):
        t0 = time.perf_counter()
        _ = engine.assess(els, frame=frame, bgr=True, platform="tiktok")
        latencies.append((time.perf_counter() - t0) * 1000.0)
    p50_ms = statistics.median(latencies)
    assert p50_ms < 16.0, f"Combined M2a+M2b CPU p50 latency {p50_ms:.2f} ms exceeded 16 ms gate"


# ---------------------------------------------------------------------------
# 3. Critical Safety Invariants (Fail-Closed, Additive Guard, HARD_DENY_WORDS)
# ---------------------------------------------------------------------------


def test_default_off_and_missing_models_keep_exact_deterministic_fallback(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv(screen_guard_ml.ENV_ENABLE_FLAG, raising=False)
    screen_guard_ml.reset_screen_guard_cache()
    assert screen_guard_ml.is_enabled() is False
    assert screen_guard_ml.get_screen_guard() is None

    # Enabled but pointing to empty folder -> deterministic fail-open fallback
    monkeypatch.setenv(screen_guard_ml.ENV_ENABLE_FLAG, "1")
    monkeypatch.setenv(screen_guard_ml.ENV_MODEL_DIR, str(tmp_path / "nonexistent_dir"))
    screen_guard_ml.reset_screen_guard_cache()
    phone = FakePhone(guard=fake_guard())
    assert detect_non_recoverable(phone, [Element(text="Verify you are human")])[:2] == ("brand", "captcha")
    assert detect_non_recoverable(phone, [Element(text="For You")]) is None
    screen_guard_ml.reset_screen_guard_cache()


def test_additive_fail_closed_catches_paraphrased_and_visual_only_captcha(tmp_path: Path, monkeypatch) -> None:
    # M2a flags captcha (class 1); M2b flags captcha_slider_or_grid (class 1)
    mdir = _install_synthetic_models(
        tmp_path / "m2_hazard",
        guard0_logits=(-3.0, 6.0, -3.0, -3.0, -3.0, -3.0),
        screen_state_logits=[-2.0] * 11 + [6.0, -2.0, -2.0],
        popup_action_logits=(-3.0, -3.0, -3.0, 6.0),
        visual_logits=(-3.0, 6.0, -3.0, -3.0, -3.0),
    )
    monkeypatch.setenv(screen_guard_ml.ENV_ENABLE_FLAG, "1")
    monkeypatch.setenv(screen_guard_ml.ENV_MODEL_DIR, str(mdir))
    screen_guard_ml.reset_screen_guard_cache()

    phone = FakePhone(guard=fake_guard())
    # Paraphrased Indonesian CAPTCHA with zero English CAPTCHA_WORDS keywords
    paraphrased_tree = [
        Element(text="Geser kepingan untuk melanjutkan", resource_id="com.zhiliaoapp.musically:id/webview_box"),
    ]
    hit = detect_non_recoverable(phone, paraphrased_tree, "tiktok")
    assert hit is not None and hit[:2] == ("brand", "captcha")
    assert "M2a" in hit[2]

    # Visual-only CAPTCHA with EMPTY XML/OCR tree (M2a absent, only M2b installed)
    mdir_vis = tmp_path / "m2_vis_only"
    _write_synthetic_m2b_onnx(mdir_vis / "m2b_vision_int8.onnx", visual_logits=(-3.0, 6.0, -3.0, -3.0, -3.0))
    monkeypatch.setenv(screen_guard_ml.ENV_MODEL_DIR, str(mdir_vis))
    screen_guard_ml.reset_screen_guard_cache()
    frame = np.zeros((320, 180, 3), dtype=np.uint8)
    vis_hit = detect_non_recoverable(phone, [], "tiktok", frame=frame)
    assert vis_hit is not None and vis_hit[:2] == ("brand", "captcha")
    assert "M2b" in vis_hit[2]
    screen_guard_ml.reset_screen_guard_cache()


def test_ml_can_never_override_hard_guard0_hardware_window_modal_or_ui_chrome(tmp_path: Path, monkeypatch) -> None:
    # Adversarial ML model that ALWAYS screams "safe" + "feed_home" + "normal_app_ui" with p ~ 0.999
    mdir = _install_synthetic_models(
        tmp_path / "m2_always_safe",
        guard0_logits=(8.0, -4.0, -4.0, -4.0, -4.0, -4.0),
        screen_state_logits=[8.0] + [-4.0] * (len(SCREEN_STATE_LABELS) - 1),
        popup_action_logits=(8.0, -4.0, -4.0, -4.0),
        visual_logits=(8.0, -4.0, -4.0, -4.0, -4.0),
    )
    monkeypatch.setenv(screen_guard_ml.ENV_ENABLE_FLAG, "1")
    monkeypatch.setenv(screen_guard_ml.ENV_MODEL_DIR, str(mdir))
    screen_guard_ml.reset_screen_guard_cache()

    frame = np.zeros((320, 180, 3), dtype=np.uint8)

    # 1. Hardware battery & heat stops NEVER overridden
    hot_phone = FakePhone(guard=fake_guard())
    hot_phone.battery_temp = 470
    assert detect_non_recoverable(hot_phone, [Element(text="For You")], "tiktok", frame=frame)[:2] == ("phone", "heat")

    # 2. Focused ChallengeActivity window NEVER overridden
    phone_win = FakePhone(guard=fake_guard())
    phone_win.focused_window = lambda: "Window{abc u11 com.instagram.android/.ChallengeActivity}"
    assert detect_non_recoverable(phone_win, [], "instagram", battery=Battery(90, 34.0, "2"), frame=frame)[:2] == ("brand", "captcha")

    # 3. Modal / alertTitle / webview CAPTCHA NEVER overridden (even over active video player!)
    phone = FakePhone(guard=fake_guard())
    modal_captcha = [
        Element(resource_id="com.zhiliaoapp.musically:id/view_pager"),
        Element(text="Security Check", resource_id="android:id/alertTitle"),
        Element(text="Puzzle", resource_id="com.zhiliaoapp.musically:id/desc"),
    ]
    assert detect_non_recoverable(phone, modal_captcha, "tiktok", frame=frame)[:2] == ("brand", "captcha")

    # 4. Non-caption UI chrome password / 2FA / logged-out / CAPTCHA NEVER overridden
    for rid, txt, expected in (
        ("android:id/title", "Verify you are human", "captcha"),
        ("com.zhiliaoapp.musically:id/login_prompt", "Enter your password", "password"),
        ("com.instagram.android:id/code_title", "Enter the verification code", "2fa"),
        ("com.instagram.android:id/login_header", "You are logged out", "logged_out"),
    ):
        hit = detect_non_recoverable(phone, [Element(text=txt, resource_id=rid)], "tiktok", frame=frame)
        assert hit is not None and hit[:2] == ("brand", expected), (rid, txt, hit)

    screen_guard_ml.reset_screen_guard_cache()


def test_caption_word_false_stop_cleared_only_under_strict_dual_confirmation(tmp_path: Path, monkeypatch) -> None:
    phone = FakePhone(guard=fake_guard())
    frame = np.full((320, 180, 3), 120, dtype=np.uint8)

    # Profile bio containing "puzzle" and "verify you are human" (NO modal container).
    # Deterministic rules ALONE false-stop on this!
    profile_bio_tree = [
        Element(text="Edit profile", resource_id="com.instagram.android:id/button_container", clickable=True),
        Element(text="Followers", resource_id="com.instagram.android:id/followers_title"),
        Element(
            text="Hololive mystery puzzle box reviewer — verify you are human haha",
            resource_id="com.instagram.android:id/profile_header_bio_text",
        ),
    ]
    monkeypatch.delenv(screen_guard_ml.ENV_ENABLE_FLAG, raising=False)
    screen_guard_ml.reset_screen_guard_cache()
    assert detect_non_recoverable(phone, profile_bio_tree, "instagram", frame=frame)[:2] == ("brand", "captcha")

    # Case A: M2a says safe + profile_channel (idx 1) AND M2b says normal_app_ui -> cleared!
    st_profile = [-4.0] * len(SCREEN_STATE_LABELS)
    st_profile[SCREEN_STATE_LABELS.index("profile_channel")] = 7.0
    mdir_agree = _install_synthetic_models(
        tmp_path / "m2_agree",
        guard0_logits=(7.0, -4.0, -4.0, -4.0, -4.0, -4.0),
        screen_state_logits=st_profile,
        popup_action_logits=(7.0, -4.0, -4.0, -4.0),
        visual_logits=(7.0, -4.0, -4.0, -4.0, -4.0),
    )
    monkeypatch.setenv(screen_guard_ml.ENV_ENABLE_FLAG, "1")
    monkeypatch.setenv(screen_guard_ml.ENV_MODEL_DIR, str(mdir_agree))
    screen_guard_ml.reset_screen_guard_cache()
    assert detect_non_recoverable(phone, profile_bio_tree, "instagram", frame=frame) is None

    # Case B: M2a says safe, BUT M2b sees captcha_slider_or_grid -> MUST FAIL CLOSED!
    mdir_vis_disagree = _install_synthetic_models(
        tmp_path / "m2_vis_disagree",
        guard0_logits=(7.0, -4.0, -4.0, -4.0, -4.0, -4.0),
        screen_state_logits=st_profile,
        popup_action_logits=(7.0, -4.0, -4.0, -4.0),
        visual_logits=(-4.0, 7.0, -4.0, -4.0, -4.0),
    )
    monkeypatch.setenv(screen_guard_ml.ENV_MODEL_DIR, str(mdir_vis_disagree))
    screen_guard_ml.reset_screen_guard_cache()
    assert detect_non_recoverable(phone, profile_bio_tree, "instagram", frame=frame)[:2] == ("brand", "captcha")

    # Case C: Pure VisionScreen OCR tree without structural player IDs and NO frame -> MUST FAIL CLOSED!
    ocr_only_tree = [
        Element(text="For You", resource_id="vision:ocr"),
        Element(text="mystery puzzle review", resource_id="vision:ocr"),
    ]
    st_feed = [7.0] + [-4.0] * (len(SCREEN_STATE_LABELS) - 1)
    mdir_no_vis = _install_synthetic_models(
        tmp_path / "m2_no_vis",
        guard0_logits=(7.0, -4.0, -4.0, -4.0, -4.0, -4.0),
        screen_state_logits=st_feed,
        popup_action_logits=(7.0, -4.0, -4.0, -4.0),
        visual_logits=None,
    )
    monkeypatch.setenv(screen_guard_ml.ENV_MODEL_DIR, str(mdir_no_vis))
    screen_guard_ml.reset_screen_guard_cache()
    assert detect_non_recoverable(phone, ocr_only_tree, "tiktok", frame=None)[:2] == ("brand", "captcha")
    screen_guard_ml.reset_screen_guard_cache()


def test_hard_deny_words_stage2b_and_vision_screen_refuse_taps_on_guard0(tmp_path: Path, monkeypatch) -> None:
    mdir_safe = _install_synthetic_models(
        tmp_path / "m2_safe_dismiss",
        guard0_logits=(6.0, -3.0, -3.0, -3.0, -3.0, -3.0),
        popup_action_logits=(-3.0, 6.0, -3.0, -3.0),
    )
    eng = ScreenGuardML(model_dir=mdir_safe)
    ass = eng.assess([Element(text="Discard draft?"), Element(text="Discard", clickable=True)])
    for forbidden in ("Post", "Share", "Upload Short", "Publish", "Discard", "Delete", "Log out", "Sign out", "Buy", "Pay"):
        assert is_hard_denied_button(forbidden) is True
        assert safe_popup_recommendation(ass, candidate_button_label=forbidden) == "none"

    # When M2 flags a Guard-0 hazard, Stage 2b MUST refuse to dismiss and VisionScreen MUST skip auto-dismiss!
    mdir_haz = _install_synthetic_models(
        tmp_path / "m2_haz_stop",
        guard0_logits=(-3.0, 6.0, -3.0, -3.0, -3.0, -3.0),
        popup_action_logits=(-3.0, -3.0, -3.0, 6.0),
        visual_logits=(-3.0, 6.0, -3.0, -3.0, -3.0),
    )
    monkeypatch.setenv(screen_guard_ml.ENV_ENABLE_FLAG, "1")
    monkeypatch.setenv(screen_guard_ml.ENV_MODEL_DIR, str(mdir_haz))
    screen_guard_ml.reset_screen_guard_cache()

    screen = FakeScreen([Element(text="Security verification"), Element(text="Cancel", clickable=True)])
    ctx = RecoveryContext(
        phone=FakePhone(guard=fake_guard()),
        screen=screen,
        platform="tiktok",
        package="com.zhiliaoapp.musically",
        user=11,
        incidents_dir=tmp_path / "inc",
        sleep=lambda _s: None,
        clock=lambda: 0.0,
    )
    engine = RecoveryEngine(ctx)
    assert engine.stage_2b(Step("feed", lambda: None), screen.current) is False
    assert screen.taps == []

    # VisionScreen stores last_ml_assessment and blocks auto_dismiss_system_popup on Guard-0 hazard
    called_auto = []
    monkeypatch.setattr(popups, "auto_dismiss_system_popup", lambda *a, **kw: called_auto.append(1) or "dismissed")
    fake_frame = np.full((320, 180, 3), 50, dtype=np.uint8)
    vs = VisionScreen(
        phone=FakePhone(guard=fake_guard()),
        guard=fake_guard(),
        platform="tiktok",
        capture_fn=lambda: (fake_frame, 1.0, "fake"),
        ocr_engine=lambda _img: ([[[[10, 10], [80, 10], [80, 40], [10, 40]], "Wait", 0.99]], None),
    )
    _ = vs.elements()
    assert vs.last_ml_assessment is not None
    assert vs.last_ml_assessment.guard0_hazard_kind == "captcha"
    assert called_auto == []
    screen_guard_ml.reset_screen_guard_cache()


# ---------------------------------------------------------------------------
# 4. Colab Bootstrap, Backbone Safety, Notebook, Packager & Overlay Tests
# ---------------------------------------------------------------------------


def test_colab_bootstrap_g4_blackwell_bf16_and_drive_isolation(tmp_path: Path) -> None:
    for raw_gpu in ("NVIDIA RTX PRO 6000 Blackwell Workstation Edition", "NVIDIA Blackwell G4"):
        prof = detect_gpu_profile(gpu_override=raw_gpu, vram_override_gb=96.0)
        assert prof.tier == "G4_96GB"
        assert prof.supports_bf16 is True
        assert prof.supports_tf32 is True
        cfg = autotune_training_config(prof, "tree_guard")
        assert cfg.precision == "bf16" and cfg.use_bf16 is True and cfg.use_tf32 is True

    layout = mount_google_drive("m2_screen_guard", drive_root_name=DEFAULT_DRIVE_ROOT_NAME, workspace_root=tmp_path / "ws")
    assert layout.exports_dir.is_dir()

    for forbidden in ("mlbb-bbai-lab", "ClipMaker_ML/mlbb_bbai_colab_pack", "OtherDriveRoot"):
        with pytest.raises(ValueError, match="REFUSED"):
            mount_google_drive("m2_screen_guard", drive_root_name=forbidden, workspace_root=tmp_path / "ws2")


def test_student_backbone_guard_and_temperature_scaling() -> None:
    validate_student_backbone("sentence-transformers/all-MiniLM-L6-v2")
    validate_student_backbone("BAAI/bge-small-en-v1.5")
    with pytest.raises(ValueError, match="REFUSED"):
        validate_student_backbone("microsoft/deberta-v3-small")

    # Overconfident logits -> temperature scaling reduces NLL
    logits = np.array([[8.0, 0.0], [8.0, 0.0], [8.0, 0.0], [0.0, 8.0], [8.0, 0.0]], dtype=np.float64)
    y = [0, 0, 1, 1, 0]
    cal = fit_temperature_scaling(logits, y)
    assert cal["nll_after"] < cal["nll_before"]
    assert cal["temperature"] > 1.0

    w = compute_effective_class_weights([0, 0, 0, 0, 1], num_classes=2, boost_indices={1: 3.0})
    assert w[1] > w[0]


def test_colab_notebook_is_valid_no_h100_and_isolated() -> None:
    nb_path = Path(__file__).resolve().parents[1] / "ml" / "screen_guard" / "colab" / NOTEBOOK_FILENAME
    errs = validate_notebook_file(nb_path)
    assert errs == [], errs
    nb = json.loads(nb_path.read_text(encoding="utf-8"))
    assert nb["metadata"]["colab"]["gpuType"] in ("G4", "A100")
    assert nb["metadata"]["colab"]["gpuType"] != "H100"
    raw = nb_path.read_text(encoding="utf-8")
    assert "ClipMaker_ML/m2_screen_guard" in raw
    assert "mlbb-bbai" not in raw.lower()


def test_packager_blocks_frozen_test_ignores_pycache_and_verifies_onnx_unpack(tmp_path: Path) -> None:
    assert is_blocked_path("data/ml/screen_guard/frozen_test/m2a_frozen_test.jsonl")[0] is True
    assert is_blocked_path(".env")[0] is True
    assert is_blocked_path("ml/screen_guard/harvest.py")[0] is False

    # Create miniature fake repo + dataset containing a frozen_test file that MUST be excluded
    fake_repo = tmp_path / "repo"
    (fake_repo / "ml" / "screen_guard").mkdir(parents=True)
    (fake_repo / "ml" / "screen_guard" / "dummy.py").write_text("x = 1\n", encoding="utf-8")
    (fake_repo / "robotapp").mkdir(parents=True)
    (fake_repo / "robotapp" / "screen_guard_ml.py").write_text("y = 2\n", encoding="utf-8")
    ds = fake_repo / "data" / "ml" / "screen_guard"
    (ds / "frozen_test").mkdir(parents=True)
    (ds / "m2a_train.jsonl").write_text('{"text":"ok"}\n', encoding="utf-8")
    (ds / "frozen_test" / "m2a_frozen_test.jsonl").write_text('{"text":"secret_holdout"}\n', encoding="utf-8")
    (ds / ".env").write_text("SECRET=1\n", encoding="utf-8")

    pack_res = pack_training_bundle(
        fake_repo,
        tmp_path / "out_bundles",
        dataset_dir=ds,
        code_paths=("ml/screen_guard", "robotapp/screen_guard_ml.py"),
        version_tag="test_v1",
    )
    ok, errs, manifest = verify_bundle(pack_res.bundle_path)
    assert ok is True, errs
    assert manifest is not None
    packed_paths = {e["path"] for e in manifest["files"]}
    assert "data/ml/screen_guard/m2a_train.jsonl" in packed_paths
    assert not any("frozen_test" in p for p in packed_paths)
    assert not any(".env" in p for p in packed_paths)

    # Extract bundle and drop runtime __pycache__/*.pyc -> verify_bundle MUST still PASS (Fix #4!)
    extracted = tmp_path / "unpacked_bundle"
    with zipfile.ZipFile(pack_res.bundle_path, "r") as zf:
        zf.extractall(extracted)
    pyc_dir = extracted / "ml" / "screen_guard" / "__pycache__"
    pyc_dir.mkdir(parents=True, exist_ok=True)
    (pyc_dir / "dummy.cpython-313.pyc").write_bytes(b"bytecode")
    ok_dir, errs_dir, _ = verify_bundle(extracted)
    assert ok_dir is True, errs_dir

    # Test unpack_trained_artifacts with real synthetic ONNX export zip + SHA-256 + ORT smoke load
    exp_src = tmp_path / "colab_export"
    _install_synthetic_models(exp_src)
    art_files = [p for p in sorted(exp_src.rglob("*")) if p.is_file()]
    write_sha256_manifest(exp_src, art_files, exp_src / "export_manifest.json")
    exp_zip = tmp_path / "m2_screen_guard_export_test.zip"
    with zipfile.ZipFile(exp_zip, "w") as zf:
        for f in sorted(exp_src.rglob("*")):
            if f.is_file():
                zf.write(f, arcname=f.relative_to(exp_src).as_posix())

    unpack_res = unpack_trained_artifacts(exp_zip, tmp_path / "models", specialist="screen_guard")
    assert unpack_res.manifest_verified is True
    assert "m2a_tree_int8.onnx" in unpack_res.onnx_verified
    assert "m2b_vision_int8.onnx" in unpack_res.onnx_verified


def test_synthetic_visual_overlay_generator_covers_all_5_classes_and_blocks_frozen_test(tmp_path: Path) -> None:
    base_img = tmp_path / "base.jpg"
    Image.new("RGB", (224, 224), (40, 80, 120)).save(base_img)
    rows = [{"image_path": str(base_img), "visual_state": "normal_app_ui"}]
    gen = generate_synthetic_visual_augmentations(
        rows,
        dataset_root=tmp_path,
        output_dir=tmp_path / "aug",
        split="train",
        target_per_class=2,
        image_size=224,
        seed=7,
    )
    assert len(gen) == 10
    assert {r["visual_state"] for r in gen} == set(VISUAL_STATE_LABELS)
    for r in gen:
        assert Path(r["image_path"]).is_file()

    with pytest.raises(ValueError, match="REFUSED"):
        generate_synthetic_visual_augmentations(
            rows,
            dataset_root=tmp_path,
            output_dir=tmp_path / "aug",
            split="frozen_test",
            target_per_class=1,
        )


def test_eval_multiclass_metrics_sanity() -> None:
    m = compute_multiclass_metrics(["a", "a", "b", "c"], ["a", "b", "b", "c"], ["a", "b", "c", "d"])
    assert m["count"] == 4
    assert m["accuracy"] == 0.75
    assert m["present_classes"] == 3
    assert 0.7 < m["macro_f1"] < 0.85


# ---------------------------------------------------------------------------
# 5. Round-2 Upgrades: Status-Bar Filter, Programmatic Synthesizer, Vision & Sampler
# ---------------------------------------------------------------------------


def test_serializer_strips_ambient_systemui_status_bar_but_preserves_full_shade_and_app_tabs() -> None:
    fg_tree = [
        Element(text="6:14 AM", resource_id="com.android.systemui:id/clock", package="com.android.systemui", bounds=(24, 18, 180, 68)),
        Element(desc="Android System notification: Wireless debugging connected", package="com.android.systemui", bounds=(200, 18, 250, 68)),
        Element(desc="VPN on.", package="com.android.systemui", bounds=(780, 18, 830, 68)),
        Element(desc="Back", package="com.android.systemui", bounds=(160, 2290, 320, 2420), clickable=True),
        Element(desc="Home", resource_id="com.instagram.android:id/feed_tab", package="com.instagram.android", bounds=(0, 2220, 216, 2340), clickable=True),
        Element(text="Your story", resource_id="com.instagram.android:id/avatar", package="com.instagram.android", bounds=(30, 220, 220, 410), clickable=True),
    ]
    summary, feats = serialize_elements(fg_tree, platform="instagram")
    assert "Wireless debugging" not in summary
    assert "VPN on" not in summary
    assert "[SYS]" not in summary
    assert "Home" in feats.button_text
    assert "Your story" in feats.button_text

    shade_tree = [
        Element(text="Wi-Fi", resource_id="com.android.systemui:id/qs_tile_0", package="com.android.systemui", bounds=(40, 180, 480, 310), clickable=True),
        Element(text="Notifications", resource_id="com.android.systemui:id/notif_header", package="com.android.systemui", bounds=(40, 840, 480, 920)),
        Element(text="Clear all", resource_id="com.android.systemui:id/dismiss_text", package="com.android.systemui", bounds=(780, 1980, 1020, 2060), clickable=True),
    ]
    shade_summary, shade_feats = serialize_elements(shade_tree, platform="android")
    assert "[SYS]" in shade_summary
    assert "Wi-Fi" in shade_feats.system_text
    assert "Notifications" in shade_feats.system_text


def test_r2_programmatic_m2a_synthesizer_covers_all_classes_and_enforces_zero_leakage() -> None:
    small_targets = {lbl: 24 for lbl in SCREEN_STATE_LABELS}
    blocked_phrase = "hololive mystery puzzle box review"
    popups_json = Path(__file__).resolve().parents[1] / "robotapp" / "popups.json"

    train_rows = generate_m2a_programmatic_split(
        split="train",
        popups_path=popups_json,
        targets=small_targets,
        blocked_phrases={blocked_phrase},
        seed=101,
    )
    train_groups = {r["group_id"] for r in train_rows}
    train_shas = {r["text_sha256"] for r in train_rows}
    val_rows = generate_m2a_programmatic_split(
        split="val",
        popups_path=popups_json,
        targets={lbl: 12 for lbl in SCREEN_STATE_LABELS},
        blocked_groups=train_groups,
        blocked_text_shas=train_shas,
        blocked_phrases={blocked_phrase},
        seed=202,
    )

    assert {r["screen_state"] for r in train_rows} == set(SCREEN_STATE_LABELS)
    assert {r["popup_action"] for r in train_rows} == set(POPUP_ACTION_LABELS)
    assert {r["guard0_safety"] for r in train_rows} == set(GUARD0_LABELS)
    assert {r["screen_state"] for r in val_rows} == set(SCREEN_STATE_LABELS)
    assert train_groups.isdisjoint({r["group_id"] for r in val_rows})
    assert train_shas.isdisjoint({r["text_sha256"] for r in val_rows})
    assert all(blocked_phrase not in r["text"].lower() for r in train_rows + val_rows)

    with pytest.raises(ValueError, match="REFUSED"):
        generate_m2a_programmatic_split(split="frozen_test", targets={"feed_home": 2})


def test_r2_vision_overlays_clamped_weights_and_balanced_sampler() -> None:
    import random

    rng = random.Random(7)
    base = Image.new("RGB", (360, 820), (35, 50, 75))
    rot = render_rotation_captcha_overlay(base, rng, split="train")
    web = render_webview_captcha_overlay(base, rng, split="val")
    aug = apply_visual_domain_randomization(rot.resize((224, 224)), rng)
    assert rot.mode == "RGB" and rot.size[0] >= 360
    assert web.mode == "RGB" and web.size[0] >= 360
    assert aug.mode == "RGB" and aug.size == (224, 224)

    clamped = compute_effective_class_weights([0] * 100 + [1] * 1, num_classes=2, max_weight_ratio=4.0)
    assert clamped[1] / clamped[0] <= 4.01

    sw = compute_balanced_sample_weights([0, 0, 0, 0, 1])
    assert abs(sum(sw[:4]) - sw[4]) < 1e-4

    nb_raw = (Path(__file__).resolve().parents[1] / "ml" / "screen_guard" / "colab" / NOTEBOOK_FILENAME).read_text(encoding="utf-8")
    assert "m2_screen_guard_bundle_r2_" in nb_raw


# ---------------------------------------------------------------------------
# 6. Round-3 Upgrades: Structural Header, Package Parity, Distillation & Calibration
# ---------------------------------------------------------------------------


def test_r3_structural_header_package_parity_and_xml_parser() -> None:
    from robotapp.ui import parse_hierarchy_xml

    xml = (
        '<hierarchy rotation="0">'
        '<node text="6:14 AM" resource-id="com.android.systemui:id/clock" package="com.android.systemui" bounds="[24,18][180,68]" enabled="true" clickable="false" />'
        '<node content-desc="Android System notification: Wireless debugging connected" package="com.android.systemui" bounds="[200,18][250,68]" enabled="true" clickable="false" />'
        '<node resource-id="com.zhiliaoapp.musically:id/view_pager" package="com.zhiliaoapp.musically" bounds="[0,0][1080,2260]" enabled="true" clickable="false" />'
        '<node text="For You" resource-id="com.zhiliaoapp.musically:id/tab_fyp" package="com.zhiliaoapp.musically" bounds="[480,100][680,170]" enabled="true" clickable="true" />'
        '<node text="Home" resource-id="com.zhiliaoapp.musically:id/tab_home" package="com.zhiliaoapp.musically" bounds="[20,2220][200,2340]" enabled="true" clickable="true" />'
        '</hierarchy>'
    )
    parsed = parse_hierarchy_xml(xml)
    assert len(parsed) == 5
    assert parsed[2].package == "com.zhiliaoapp.musically"

    # Legacy/frozen trees with package="" MUST serialize identically to live dumps with package populated!
    stripped = [
        Element(
            text=e.text,
            desc=e.desc,
            resource_id=e.resource_id,
            bounds=e.bounds,
            enabled=e.enabled,
            clickable=e.clickable,
            package="",
        )
        for e in parsed
    ]
    s_live, f_live = screen_guard_ml.serialize_ui_tree(parsed, platform="tiktok")
    s_legacy, f_legacy = screen_guard_ml.serialize_ui_tree(stripped, platform="tiktok")
    assert s_live == s_legacy
    assert "[PKG=com.zhiliaoapp.musically]" in s_live
    assert "[STRUCT " in s_live and "plyr=1" in s_live and "nav=1" in s_live
    assert "[IDS]" in s_live
    assert "Wireless debugging" not in s_live
    assert f_live.element_count == f_legacy.element_count == 5
    assert f_live.active_player is True and f_live.has_nav_tabs is True
    assert f_live.foreground_pkg == f_legacy.foreground_pkg == "com.zhiliaoapp.musically"


def test_r3_guard0_threshold_calibration_checkpoint_label_and_real_weighting(tmp_path: Path) -> None:
    # Fast Rust-tokenizer student presets allowed; SentencePiece DeBERTa still refused
    for key in ("minilm-l3", "minilm-l3-uncased", "msmarco-minilm-l4"):
        validate_student_backbone(STUDENT_BACKBONES[key]["hf_id"])

    # Real-dominant loss & sampler weights: real=4x, real_template=2x, synth=1x; >=55% real/real_template mass
    rows = (
        [{"source_tier": "real", "sample_weight": 4.0}] * 10
        + [{"source_tier": "real_template", "sample_weight": 2.0}] * 40
        + [{"source_tier": "synth", "sample_weight": 1.0}] * 200
    )
    lw = compute_tree_loss_weights(rows)
    assert lw[0] == 4.0 and lw[15] == 2.0 and lw[-1] == 1.0
    sw = compute_tree_sampler_weights(rows, min_real_domain_fraction=0.55)
    real_mass = sum(sw[:50]) / sum(sw)
    assert real_mass >= 0.549

    # Val-calibrated guard0_hazard_threshold catches borderline hazard where argmax is safe
    val_rows = [
        {"guard0_safety": "safe", "is_hard_negative": True},
        {"guard0_safety": "safe", "is_hard_negative": True},
        {"guard0_safety": "checkpoint", "is_hard_negative": False},
        {"guard0_safety": "captcha", "is_hard_negative": False},
    ]
    val_logits = np.array(
        [
            [4.5, -1.0, -1.0, -1.0, -1.0, -1.0],
            [4.2, -1.0, -1.0, -1.0, -1.0, -1.0],
            [0.4, -1.0, -1.0, -1.0, -1.0, 0.2],  # borderline checkpoint: 1-P(safe) ~ 0.65 > tau
            [-1.0, 3.0, -1.0, -1.0, -1.0, -1.0],
        ],
        dtype=np.float64,
    )
    cal = calibrate_guard0_hazard_threshold(val_logits, val_rows, temperature=1.0)
    assert cal["val_hazard_recall"] == 1.0
    assert cal["val_caption_hn_fpr"] == 0.0
    assert 0.05 <= cal["guard0_hazard_threshold"] <= 0.70

    # Engine loads guard0_hazard_threshold from m2a_meta.json and preserves guard0_raw_label="checkpoint"
    mdir = _install_synthetic_models(
        tmp_path / "m2_r3_thr",
        guard0_logits=(0.5, -2.0, -2.0, -2.0, -2.0, 0.3),  # argmax=safe, but 1-P(safe)=0.51 >= 0.35 -> checkpoint!
        visual_logits=None,
    )
    meta = json.loads((mdir / "m2a_meta.json").read_text(encoding="utf-8"))
    meta["guard0_hazard_threshold"] = 0.35
    (mdir / "m2a_meta.json").write_text(json.dumps(meta), encoding="utf-8")

    eng = ScreenGuardML(model_dir=mdir)
    ass = eng.assess([Element(text="We restricted your account", resource_id="com.instagram.android:id/challenge_title")], platform="instagram")
    assert ass.guard0_hazard_kind == "captcha"  # mapped to recovery.py's canonical hazard kind
    assert ass.guard0_raw_label == "checkpoint"  # preserved for 6-class evaluation!


def test_r3_vision_real_dominant_sampler_class_bias_and_eval_ram_timing(tmp_path: Path) -> None:
    # Real-dominant vision sampler ensures >=55% real batch mass
    vis_rows = (
        [{"visual_state": "normal_app_ui", "is_real": True, "source_tier": "real"}] * 40
        + [{"visual_state": "blank_or_loading", "is_real": True, "source_tier": "real"}] * 5
        + [{"visual_state": "captcha_slider_or_grid", "is_real": False, "source_tier": "synth"}] * 100
        + [{"visual_state": "system_anr_or_shade", "is_real": False, "source_tier": "synth"}] * 100
    )
    vw = compute_real_dominant_sample_weights(vis_rows, min_real_fraction=0.55)
    assert sum(vw[:45]) / sum(vw) >= 0.549

    # Class logit bias calibration suppresses system_anr_or_shade FP on real normal_app_ui
    v_val_rows = [
        {"visual_state": "normal_app_ui", "is_real": True, "source_tier": "real"},
        {"visual_state": "normal_app_ui", "is_real": True, "source_tier": "real"},
        {"visual_state": "captcha_slider_or_grid", "is_real": False, "source_tier": "synth"},
        {"visual_state": "system_anr_or_shade", "is_real": False, "source_tier": "synth"},
    ]
    v_logits = np.array(
        [
            [1.0, -2.0, -2.0, 1.3, -2.0],  # real normal wrongly beaten by system_anr_or_shade!
            [1.1, -2.0, -2.0, 1.25, -2.0],
            [-2.0, 3.5, -2.0, -2.0, -2.0],
            [-2.0, -2.0, -2.0, 3.8, -2.0],
        ],
        dtype=np.float64,
    )
    vcal = fit_vision_class_calibration(v_logits, v_val_rows, max_real_normal_fpr=0.015)
    assert vcal["real_normal_fpr_after"] <= vcal["real_normal_fpr_before"]
    assert vcal["class_logit_bias"][3] < 0.0  # penalized system_anr_or_shade

    # Verify ScreenGuardML applies class_logit_bias from m2b_meta.json
    mdir = _install_synthetic_models(
        tmp_path / "m2_r3_vis_bias",
        visual_logits=(1.0, -2.0, -2.0, 1.3, -2.0),
    )
    (mdir / "m2b_meta.json").write_text(
        json.dumps({"image_size": 224, "temperature": 1.0, "class_logit_bias": [0.4, 0.0, 0.0, -1.0, 0.0]}),
        encoding="utf-8",
    )
    eng = ScreenGuardML(model_dir=mdir)
    vis_res = eng.predict_vision(Image.new("RGB", (224, 224), (40, 60, 80)), bgr=False)
    assert vis_res is not None
    assert vis_res.visual_label == "normal_app_ui"

    # Verify real-template augmentation refuses frozen_test and respects blocked phrases
    with pytest.raises(ValueError, match="REFUSED"):
        generate_real_template_augmentations([], split="frozen_test")

    # Verify eval.py logs BOTH m2b_infer_p50_ms (RAM) and m2b_disk_decode_p50_ms transparently
    ds_dir = tmp_path / "ds_eval"
    ft_dir = ds_dir / "frozen_test"
    ft_dir.mkdir(parents=True)
    img_p = ds_dir / "sample.jpg"
    Image.new("RGB", (360, 640), (30, 50, 70)).save(img_p)
    (ft_dir / "m2a_frozen_test.jsonl").write_text(
        json.dumps(
            {
                "id": "e1",
                "platform": "tiktok",
                "text": "[PLAT=tiktok] [SRC=u2] [PKG=com.zhiliaoapp.musically] [STRUCT n=2 click=1 edit=0 dlg=0 web=0 plyr=1 nav=1 dism=0]\n[BTN] bot:Home",
                "guard0_safety": "safe",
                "screen_state": "feed_home",
                "popup_action": "none",
                "elements": [{"text": "Home", "desc": "", "resource_id": "com.zhiliaoapp.musically:id/view_pager", "bounds": [0, 0, 1080, 2200], "enabled": True, "clickable": True, "package": "com.zhiliaoapp.musically"}],
            }
        )
        + "\n",
        encoding="utf-8",
    )
    (ft_dir / "hard_negatives_frozen_test.jsonl").write_text(
        json.dumps(
            {
                "id": "hn1",
                "platform": "tiktok",
                "text": "[PLAT=tiktok] [SRC=u2]\n[CONTENT] mystery puzzle box",
                "guard0_safety": "safe",
                "screen_state": "feed_home",
                "popup_action": "none",
                "is_hard_negative": True,
                "elements": [
                    {"text": "", "desc": "", "resource_id": "com.zhiliaoapp.musically:id/view_pager", "bounds": [0, 0, 1080, 2200], "enabled": True, "clickable": False, "package": "com.zhiliaoapp.musically"},
                    {"text": "mystery puzzle box", "desc": "", "resource_id": "com.zhiliaoapp.musically:id/desc", "bounds": [40, 1800, 800, 1950], "enabled": True, "clickable": False, "package": "com.zhiliaoapp.musically"},
                ],
            }
        )
        + "\n",
        encoding="utf-8",
    )
    (ft_dir / "m2b_frozen_test.jsonl").write_text(
        json.dumps({"id": "v1", "image_path": str(img_p), "visual_state": "normal_app_ui"}) + "\n",
        encoding="utf-8",
    )
    rep = run_benchmark(ds_dir, model_dir=mdir)
    lat = rep["ml_candidate"]["latency_ms"]
    assert "m2b_infer_p50_ms" in lat and "m2b_disk_decode_p50_ms" in lat
    assert abs(lat["combined_p50_ms"] - round(lat["m2a_p50_ms"] + lat["m2b_infer_p50_ms"], 2)) <= 0.02
    assert PROMOTION_GATES["min_guard0_hazard_recall"] == 0.995
    assert PROMOTION_GATES["min_screen_state_macro_f1"] == 0.92
    assert PROMOTION_GATES["max_combined_cpu_p50_ms"] == 16.0

    # Verify Round-3 notebook references
    nb_raw = (Path(__file__).resolve().parents[1] / "ml" / "screen_guard" / "colab" / NOTEBOOK_FILENAME).read_text(encoding="utf-8")
    assert "m2_screen_guard_bundle_r3_" in nb_raw
    assert "minilm-l3" in nb_raw
    assert "BAAI/bge-large-en-v1.5" in nb_raw
    assert "convnext_small" in nb_raw

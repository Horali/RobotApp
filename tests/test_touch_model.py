"""Unit and physics tests for robotapp.touch_model and template bank integrity."""

from __future__ import annotations

import ast
import gzip
import hashlib
import json
import math
import subprocess
import sys
from pathlib import Path

import pytest

from robotapp.touch_model import (
    DEFAULT_TEMPLATE_PATH,
    INFINIX_HEIGHT,
    INFINIX_WIDTH,
    TouchSample,
    TouchStroke,
    TouchSynthesizer,
    from_live_motion_probe,
)

REPO_ROOT = Path(__file__).resolve().parent.parent


def _is_eval_user(uid: str) -> bool:
    return (hashlib.sha256(uid.encode("utf-8")).digest()[0] % 2) == 1


def test_pure_stdlib_zero_ml_runtime_imports() -> None:
    """robotapp/touch_model.py must NEVER import numpy, sklearn, scipy, or lightgbm."""
    src = (REPO_ROOT / "robotapp" / "touch_model.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    forbidden = {"numpy", "np", "scipy", "sklearn", "lightgbm", "pandas", "torch"}
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imported.add(alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module.split(".")[0])
    assert imported.isdisjoint(forbidden), f"Forbidden ML imports in touch_model.py: {imported & forbidden}"

    # Verify importing in an isolated interpreter with stdlib only works
    code = (
        "import sys; sys.path = [p for p in sys.path if 'ml-site' not in p and 'site-packages' not in p]; "
        f"sys.path.insert(0, {str(REPO_ROOT)!r}); "
        "from robotapp.touch_model import TouchSynthesizer; "
        "s = TouchSynthesizer(seed=7); st = s.feed_swipe(); assert len(st.samples) >= 5"
    )
    proc = subprocess.run([sys.executable, "-S", "-c", code], capture_output=True, text=True)
    assert proc.returncode == 0, f"Stdlib-only import failed: {proc.stderr}"


def test_template_bank_size_and_zero_odd_hash_leakage() -> None:
    """Template bank must exist, be <= 2 MB, and contain ZERO odd-hash sealed users."""
    assert DEFAULT_TEMPLATE_PATH.exists(), f"Missing template bank at {DEFAULT_TEMPLATE_PATH}"
    size_bytes = DEFAULT_TEMPLATE_PATH.stat().st_size
    assert 10_000 < size_bytes <= 2 * 1024 * 1024, f"Template bank size out of bounds: {size_bytes} bytes"

    with gzip.open(DEFAULT_TEMPLATE_PATH, "rt", encoding="utf-8") as f:
        bank = json.load(f)

    assert bank["split_rule"] == "sha256(uid)[0] % 2 == 0"
    for ds_name in ("bioident", "touchalytics"):
        ds = bank["datasets"][ds_name]
        even_uids = ds["even_user_ids"]
        assert len(even_uids) >= 20
        leaked = [uid for uid in even_uids if _is_eval_user(uid)]
        assert not leaked, f"SEALED SPLIT LEAKAGE in {ds_name}: {leaked}"
        for u_obj in ds["users"]:
            assert not _is_eval_user(u_obj["uid"])
        assert len(ds["templates"]) >= 500


def test_deterministic_seed_reproducibility() -> None:
    s1 = TouchSynthesizer(seed=1234)
    s2 = TouchSynthesizer(seed=1234)
    st1 = s1.feed_swipe(1080, 2460, direction="up")
    st2 = s2.feed_swipe(1080, 2460, direction="up")
    assert st1 == st2

    t1 = s1.tap(540, 1200)
    t2 = s2.tap(540, 1200)
    assert t1 == t2


def test_swipe_and_synthesize_swipe_infinix_physics() -> None:
    synth = TouchSynthesizer(seed=42, profile_id="acct_01")
    for fn in (
        lambda: synth.swipe((520, 1850), (555, 620), width=1080, height=2460),
        lambda: synth.synthesize_swipe(520, 1850, 555, 620, width=1080, height=2460, duration_ms=260),
    ):
        st = fn()
        assert isinstance(st, TouchStroke)
        assert st.direction == "up"
        assert len(st.samples) >= 5
        assert st.samples[0].t_ms == 0.0
        # Monotonic timestamps
        for i in range(1, len(st.samples)):
            assert st.samples[i].t_ms >= st.samples[i - 1].t_ms
        # Endpoints match requested start/end
        assert abs(st.samples[0].x - 520.0) <= 1.0
        assert abs(st.samples[0].y - 1850.0) <= 1.0
        assert abs(st.samples[-1].x - 555.0) <= 1.0
        assert abs(st.samples[-1].y - 620.0) <= 1.0
        # Realistic Infinix X6815D sensor ranges and non-constant variation
        ps = [s.pressure for s in st.samples]
        sz = [s.size for s in st.samples]
        tmaj = [s.touch_major for s in st.samples]
        assert all(0.15 <= p <= 0.85 for p in ps)
        assert all(0.04 <= a <= 0.35 for a in sz)
        assert all(4.0 <= m <= 35.0 for m in tmaj)
        assert len(set(ps)) >= 2
        assert len(set(sz)) >= 2
        # Terminal ACTION_UP copies last MOVE position
        assert st.samples[-1].x == st.samples[-2].x
        assert st.samples[-1].y == st.samples[-2].y


@pytest.mark.parametrize("direction", ["up", "down", "left", "right"])
def test_feed_swipe_all_directions(direction: str) -> None:
    synth = TouchSynthesizer(seed=99)
    st = synth.feed_swipe(width=INFINIX_WIDTH, height=INFINIX_HEIGHT, direction=direction)
    assert st.kind == "feed_swipe"
    assert st.direction == direction
    assert len(st.samples) >= 5
    dx = st.samples[-1].x - st.samples[0].x
    dy = st.samples[-1].y - st.samples[0].y
    assert math.hypot(dx, dy) >= 200.0
    for s in st.samples:
        assert 0.0 <= s.x <= INFINIX_WIDTH - 1
        assert 0.0 <= s.y <= INFINIX_HEIGHT - 1
        assert 0.15 <= s.pressure <= 0.85
        assert 0.04 <= s.size <= 0.35
        assert s.touch_major >= s.touch_minor > 0.0


def test_tap_micro_drift_and_viscoelastic_pulse() -> None:
    synth = TouchSynthesizer(seed=77)
    for _ in range(15):
        st = synth.tap(540, 1230, width=1080, height=2460)
        assert st.kind == "tap"
        assert st.direction == "tap"
        # DOWN + (2..8 MOVEs) + UP => 4..10 total samples
        n_moves = len(st.samples) - 2
        assert 2 <= n_moves <= 8
        assert 40.0 <= st.duration_ms <= 165.0
        drifts = [math.hypot(s.x - st.samples[0].x, s.y - st.samples[0].y) for s in st.samples]
        assert 0.5 <= max(drifts) <= 7.0
        # Viscoelastic pressure pulse (varies during contact)
        ps = [s.pressure for s in st.samples]
        assert all(0.15 <= p <= 0.85 for p in ps)
        assert max(ps) > min(ps)
        assert st.samples[-1].x == st.samples[-2].x
        assert st.samples[-1].y == st.samples[-2].y


def test_long_press_duration_and_tremor() -> None:
    synth = TouchSynthesizer(seed=101)
    st = synth.long_press(540, 1200, width=1080, height=2460, duration_ms=650)
    assert st.kind == "long_press"
    assert st.direction == "tap"
    assert 600.0 <= st.duration_ms <= 700.0
    assert len(st.samples) >= 20
    drifts = [math.hypot(s.x - st.samples[0].x, s.y - st.samples[0].y) for s in st.samples]
    assert 0.5 <= max(drifts) <= 15.0
    assert len({s.pressure for s in st.samples}) >= 3


def test_synthesize_for_eval_non_replay_and_user_consistency() -> None:
    synth = TouchSynthesizer(seed=2026)
    for ds in ("bioident", "touchalytics"):
        items = synth.synthesize_for_eval(ds, n_users=5, strokes_per_user=12, seed=555)
        assert len(items) == 60
        users = {uid for uid, _, _ in items}
        assert len(users) == 5
        starts = set()
        for uid, sid, st in items:
            assert uid.startswith("syn_")
            assert sid.startswith(uid)
            assert len(st.samples) >= 5
            assert 40.0 <= st.duration_ms <= 2500.0
            starts.add((round(st.samples[0].x, 1), round(st.samples[0].y, 1)))
            for i in range(1, len(st.samples)):
                assert st.samples[i].t_ms >= st.samples[i - 1].t_ms
        # Diverse start points across synthesized strokes
        assert len(starts) >= 45


def test_from_live_motion_probe_roundtrip_and_eval_live_jsonl(tmp_path: Path) -> None:
    synth = TouchSynthesizer(seed=314)
    jsonl_path = tmp_path / "probe_capture.jsonl"
    lines: list[str] = []
    base_t = 1_700_000_000_000
    for idx in range(6):
        st = synth.feed_swipe(1080, 2460, direction="up")
        evts = st.to_motion_events(device_id=4, tool_type=1, flags=0, down_time_ms=base_t + idx * 1000)
        for ev in evts:
            ev["user_id"] = f"probe_u{idx // 3}"
            ev["session_id"] = f"probe_s{idx // 3}"
            lines.append(json.dumps(ev))
    jsonl_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    parsed = from_live_motion_probe(jsonl_path, return_metadata=True)
    assert len(parsed) == 6
    for stroke, meta in parsed:
        assert isinstance(stroke, TouchStroke)
        assert stroke.direction == "up"
        assert meta["device_id"] == 4
        assert meta["is_virtual"] is False
        assert meta["flags_max"] == 0
        assert meta["history_max"] >= 1
        assert len(stroke.samples) >= 5

    # Also test stroke-per-line schema
    stroke_line_path = tmp_path / "strokes.jsonl"
    st = synth.feed_swipe(1080, 2460, direction="up")
    stroke_line_path.write_text(
        json.dumps({"kind": "feed_swipe", "deviceId": 4, "isVirtual": False, "flags": 0, "historySize": 2, "events": st.to_motion_events(device_id=4)}) + "\n",
        encoding="utf-8",
    )
    parsed2 = TouchStroke.from_live_motion_probe(stroke_line_path)
    assert len(parsed2) == 1
    assert parsed2[0].direction == "up"


def test_eval_live_jsonl_uhid_size_zero_schema(tmp_path: Path) -> None:
    """Verify `--live-jsonl` handles UHID strokes (deviceId>0, flags=0, historySize>0, size=0)."""
    from tools.eval_input_fidelity import evaluate_live_jsonl

    synth = TouchSynthesizer(seed=909)
    jsonl_path = tmp_path / "uhid_capture.jsonl"
    lines: list[str] = [json.dumps({"type": "snapshot", "accessibility": {"isEnabled": False}})]
    base_t = 1_700_000_000_000
    for idx in range(4):
        st = synth.feed_swipe(1080, 2460, direction="up")
        evts = st.to_motion_events(device_id=5, tool_type=1, flags=0, down_time_ms=base_t + idx * 1000)
        for ev in evts:
            # Match exact MotionProbe.apk JSONL format (nested inputDevice.isVirtual + size=0 on UHID)
            ev["type"] = "motion"
            ev["channel"] = "touch"
            ev.pop("isVirtual", None)
            ev["inputDevice"] = {"id": 5, "name": "qwerty2", "isVirtual": False, "isExternal": False}
            ev["size"] = 0.0
            ev["touchMajor"] = 0.0
            ev["touchMinor"] = 0.0
            lines.append(json.dumps(ev))
    jsonl_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    res = evaluate_live_jsonl(jsonl_path)
    hw = res["hardware_checks"]
    assert hw["valid_strokes"] == 4
    assert hw["device_id_gt_0_rate"] == 1.0
    assert hw["not_virtual_rate"] == 1.0
    assert hw["flags_zero_rate"] == 1.0
    assert hw["history_gt_0_rate"] == 1.0
    assert hw["non_const_pressure_rate"] == 1.0
    assert hw["uhid_hardware_flags_pass"] is True
    assert "top_z_score_deviations" in res


def test_from_live_motion_probe_skips_hud_and_sensor_records(tmp_path: Path) -> None:
    synth = TouchSynthesizer(seed=515)
    jsonl_path = tmp_path / "feed_capture.jsonl"
    lines: list[str] = [
        json.dumps({"type": "snapshot", "feedMode": True}),
        json.dumps({"type": "sensor", "sensor": "accel", "x": 0.1, "y": 4.2, "z": 8.9}),
    ]
    st = synth.feed_swipe(1080, 2460, direction="up")
    for ev in st.to_motion_events(device_id=31, tool_type=1, flags=0, down_time_ms=1_700_000_000_000):
        ev["type"] = "motion"
        ev["channel"] = "touch"
        ev["inputDevice"] = {"id": 31, "name": "mtk-tpd", "isVirtual": False, "isExternal": False}
        lines.append(json.dumps(ev))
    # Simulate tapping the DONE button in the HUD bar (must be skipped)
    tap_st = synth.tap(980, 90)
    for ev in tap_st.to_motion_events(device_id=31, tool_type=1, flags=0, down_time_ms=1_700_000_005_000):
        ev["type"] = "motion"
        ev["channel"] = "touch"
        ev["hudTouch"] = True
        lines.append(json.dumps(ev))
    lines.append(json.dumps({"type": "session_end", "swipes": 1, "taps": 0, "reason": "done_button"}))
    jsonl_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    parsed = from_live_motion_probe(jsonl_path, return_metadata=True)
    assert len(parsed) == 1
    stroke, meta = parsed[0]
    assert stroke.direction == "up"
    assert meta["device_id"] == 31
    assert meta["device_name"] == "mtk-tpd"
    assert meta["is_virtual"] is False


def test_infinix_template_bank_size_and_zero_odd_block_leakage() -> None:
    """Infinix mtk-tpd template bank must be compact and contain ONLY even 9-stroke blocks."""
    from robotapp.touch_model import DEFAULT_INFINIX_TEMPLATE_PATH

    assert DEFAULT_INFINIX_TEMPLATE_PATH.exists(), f"Missing {DEFAULT_INFINIX_TEMPLATE_PATH}"
    size_b = DEFAULT_INFINIX_TEMPLATE_PATH.stat().st_size
    assert 2_000 < size_b <= 256 * 1024
    with gzip.open(DEFAULT_INFINIX_TEMPLATE_PATH, "rt", encoding="utf-8") as f:
        bank = json.load(f)
    assert bank["device"] == "Infinix_X6815D_mtk-tpd"
    assert bank["hardware"]["pressure_const"] == 1.0
    assert bank["hardware"]["size_max"] == 100
    assert bank["hardware"]["equal_major_minor"] is True
    assert len(bank["swipes"]) >= 50
    leaked_blocks = [sw["blk"] for sw in bank["swipes"] if int(sw["blk"]) % 2 != 0]
    assert not leaked_blocks, f"SEALED ODD-BLOCK LEAKAGE: {leaked_blocks}"


def test_infinix_mtk_hardware_profile_physics() -> None:
    """Infinix hardware profile must emit 240 Hz integer-grid strokes matching real mtk-tpd."""
    synth = TouchSynthesizer(seed=2026, hardware_profile="infinix_mtk")
    st = synth.feed_swipe(1080, 2460, direction="up")
    assert st.direction == "up"
    assert len(st.samples) >= 8
    assert all(s.pressure == 1.0 for s in st.samples)
    assert all(0.01 <= s.size <= 0.15 for s in st.samples)
    assert all(s.touch_major == s.touch_minor for s in st.samples)
    assert all(s.x == round(s.x) and s.y == round(s.y) for s in st.samples)
    assert len({s.size for s in st.samples}) >= 2

    tp = synth.tap(540, 1200)
    assert tp.kind == "tap"
    assert all(s.pressure == 1.0 for s in tp.samples)
    assert all(s.touch_major == s.touch_minor for s in tp.samples)

    eval_items = synth.synthesize_for_eval("infinix_x6815d", n_users=4, strokes_per_user=9, seed=77)
    assert len(eval_items) == 36
    assert len({uid for uid, _, _ in eval_items}) == 4




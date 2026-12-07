"""Build the Infinix X6815D hardware-native 240 Hz mtk-tpd template bank strictly from EVEN time blocks.

Reads `data/detect/human_infinix_5min.jsonl` (real hardware `Device 3: mtk-tpd` capture),
splits valid swipes (`disp >= 80 px, len >= 5`) into 9-stroke sequential blocks (`blk = i // 9`),
and stores ONLY EVEN blocks (`blk % 2 == 0`) into `robotapp/data/infinix_templates.json.gz`.
ODD blocks (`blk % 2 == 1`) remain 100% SEALED for held-out adversarial evaluation.
"""

from __future__ import annotations

import gzip
import json
import math
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from robotapp.touch_model import INFINIX_HEIGHT, INFINIX_WIDTH, from_live_motion_probe

DEFAULT_INPUT = REPO_ROOT / "data" / "detect" / "human_infinix_5min.jsonl"
DEFAULT_OUTPUT = REPO_ROOT / "robotapp" / "data" / "infinix_templates.json.gz"
BLOCK_SIZE = 9


def _classify_dir(dx: float, dy: float) -> str:
    if abs(dy) >= abs(dx):
        return "up" if dy < 0 else "down"
    return "left" if dx < 0 else "right"


def build_infinix_bank(
    jsonl_path: Path = DEFAULT_INPUT,
    out_path: Path = DEFAULT_OUTPUT,
) -> dict[str, Any]:
    parsed = from_live_motion_probe(jsonl_path, return_metadata=True, history_mode="raw_kernel")
    swipes_all: list[tuple[Any, dict[str, Any]]] = []
    taps_all: list[tuple[Any, dict[str, Any]]] = []

    for st, meta in parsed:
        pts = st.samples
        if len(pts) < 2:
            continue
        dx = pts[-1].x - pts[0].x
        dy = pts[-1].y - pts[0].y
        disp = math.hypot(dx, dy)
        if disp >= 80.0 and len(pts) >= 5:
            swipes_all.append((st, meta))
        elif disp < 80.0 and pts[-1].t_ms <= 450.0:
            taps_all.append((st, meta))

    train_swipes: list[dict[str, Any]] = []
    even_blocks: list[int] = []
    odd_count = 0

    for idx, (st, _meta) in enumerate(swipes_all):
        blk = idx // BLOCK_SIZE
        if blk % 2 != 0:
            odd_count += 1
            continue
        if blk not in even_blocks:
            even_blocks.append(blk)

        pts = st.samples
        ts = [float(s.t_ms) for s in pts]
        dts = [0] + [max(0, int(round(ts[i] - ts[i - 1]))) for i in range(1, len(ts))]
        xs = [max(0, min(INFINIX_WIDTH - 1, int(round(s.x)))) for s in pts]
        ys = [max(0, min(INFINIX_HEIGHT - 1, int(round(s.y)))) for s in pts]
        szs = [max(1, min(100, int(round(s.size * 100.0)))) for s in pts]

        # Detect whether terminal ACTION_UP repeats the final active position
        has_dup_up = len(pts) >= 3 and xs[-1] == xs[-2] and ys[-1] == ys[-2]
        m_act = (len(pts) - 1) if has_dup_up else len(pts)
        dx = float(xs[m_act - 1] - xs[0])
        dy = float(ys[m_act - 1] - ys[0])
        disp = math.hypot(dx, dy)
        ang = math.atan2(dy, dx)

        # Peak velocity timing fraction
        best_v = -1.0
        tp = 0.4
        dur = max(1.0, float(ts[-1] - ts[0]))
        for i in range(1, m_act):
            dt_i = max(1.0, ts[i] - ts[i - 1])
            v_i = math.hypot(xs[i] - xs[i - 1], ys[i] - ys[i - 1]) / dt_i
            if v_i > best_v:
                best_v = v_i
                tp = (ts[i] - ts[0]) / dur

        train_swipes.append(
            {
                "blk": blk,
                "dir": _classify_dir(dx, dy),
                "m": m_act,
                "dur": round(dur, 1),
                "disp": round(disp, 1),
                "ang": round(ang, 4),
                "tp": round(tp, 3),
                "dt": dts,
                "x": xs,
                "y": ys,
                "sz": szs,
            }
        )

    train_taps: list[dict[str, Any]] = []
    for idx, (st, _meta) in enumerate(taps_all):
        if idx % 2 != 0:
            continue
        pts = st.samples
        ts = [float(s.t_ms) for s in pts]
        dts = [0] + [max(0, int(round(ts[i] - ts[i - 1]))) for i in range(1, len(ts))]
        x0, y0 = int(round(pts[0].x)), int(round(pts[0].y))
        dxs = [int(round(s.x)) - x0 for s in pts]
        dys = [int(round(s.y)) - y0 for s in pts]
        szs = [max(1, min(100, int(round(s.size * 100.0)))) for s in pts]
        train_taps.append({"dt": dts, "dx": dxs, "dy": dys, "sz": szs})

    bank = {
        "version": 1,
        "device": "Infinix_X6815D_mtk-tpd",
        "split_rule": f"block_idx = swipe_idx // {BLOCK_SIZE}; train iff block_idx % 2 == 0",
        "block_size": BLOCK_SIZE,
        "screen": {"width": INFINIX_WIDTH, "height": INFINIX_HEIGHT},
        "hardware": {
            "name": "mtk-tpd",
            "bus": 0,
            "scale": 1,
            "pressure_max": 1000,
            "pressure_const": 1.0,
            "size_max": 100,
            "equal_major_minor": True,
            "polling_hz": 240,
        },
        "even_blocks": even_blocks,
        "n_train_swipes": len(train_swipes),
        "n_sealed_odd_swipes": odd_count,
        "swipes": train_swipes,
        "taps": train_taps,
    }

    out_path.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(out_path, "wt", encoding="utf-8", compresslevel=9) as f:
        json.dump(bank, f, separators=(",", ":"))

    size_b = out_path.stat().st_size
    print(
        f"Built {out_path} ({size_b:,} bytes): {len(train_swipes)} even-block train swipes "
        f"({len(even_blocks)} blocks; {odd_count} odd-block swipes SEALED), {len(train_taps)} train taps."
    )
    return bank


if __name__ == "__main__":
    build_infinix_bank()

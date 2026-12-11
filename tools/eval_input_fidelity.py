"""Un-gameable adversarial input-fidelity evaluation harness.

Evaluates synthetic touch strokes (or live Infinix X6815D MotionProbe JSONL
captures) against SEALED held-out real human Android users (`sha256(uid)[0] % 2 == 1`)
from BioIdent and Touchalytics.

Strict anti-gaming guarantees:
1. Disjoint user split: odd-hash users are sealed evaluation humans; training
   templates may ONLY use even-hash users (`sha256(uid)[0] % 2 == 0`).
2. Strict `StratifiedGroupKFold(n_splits=5)` grouped by `user_id` (NEVER session).
3. Six independent adversary families:
   - LightGBM (60-95 kinematic + timing + spectral + sensor features)
   - RandomForest
   - ExtraTrees
   - LogisticRegression (StandardScaler)
   - MLP (StandardScaler, 128-64)
   - RawSequence-LGBM (32-point resampled raw waveform directly)
4. Reports BOTH `with_metadata` and `kinematics_only`, AND BOTH stroke-level
   and user/session-level ROC-AUC.
5. Mandatory sanity checks on every run:
   - Human-vs-Human on sealed odd-hash users (~0.50 AUC).
   - Legacy robotapp/human.py Bezier baseline (~0.99-1.00 AUC).
   - Non-Replay / Diversity proof against ALL training templates in normalized
     32-point `(x, y, t, p, s)` space (`min NN > 0.02`, `median NN > 0.08`).
"""

from __future__ import annotations

import argparse
import csv
import gzip
import hashlib
import json
import math
import sys
import warnings
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

def _resolve_data_root(repo_root: Path) -> Path:
    """Resolve `data/detect` in this checkout, falling back read-only to the main git worktree if needed."""
    if (repo_root / "data" / "detect").exists():
        return repo_root
    git_marker = repo_root / ".git"
    if git_marker.is_file():
        try:
            text = git_marker.read_text(encoding="utf-8", errors="replace").strip()
            if text.lower().startswith("gitdir:"):
                gitdir = Path(text.split(":", 1)[1].strip())
                if not gitdir.is_absolute():
                    gitdir = (repo_root / gitdir).resolve()
                if gitdir.parent.name == "worktrees" and gitdir.parent.parent.name == ".git":
                    main_root = gitdir.parent.parent.parent
                    if (main_root / "data" / "detect").exists():
                        return main_root
        except OSError:
            pass
    return repo_root


REPO_ROOT = Path(__file__).resolve().parent.parent
DATA_ROOT = _resolve_data_root(REPO_ROOT)
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
for extra in (
    DATA_ROOT / "data" / "detect" / "ml-site",
    REPO_ROOT / "data" / "detect" / "ml-site",
    DATA_ROOT / ".venv" / "Lib" / "site-packages",
    REPO_ROOT / ".venv" / "Lib" / "site-packages",
):
    if extra.exists() and str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

import numpy as np
try:
    from lightgbm import LGBMClassifier
except ModuleNotFoundError:  # pragma: no cover - optional when only hardware checks run
    LGBMClassifier = None  # type: ignore[assignment,misc]
try:
    from sklearn.ensemble import ExtraTreesClassifier, RandomForestClassifier
    from sklearn.linear_model import LogisticRegression
    from sklearn.metrics import roc_auc_score
    from sklearn.model_selection import StratifiedGroupKFold
    from sklearn.neural_network import MLPClassifier
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler
except ModuleNotFoundError:  # pragma: no cover - optional when only hardware checks run
    ExtraTreesClassifier = None  # type: ignore[assignment,misc]
    RandomForestClassifier = None  # type: ignore[assignment,misc]
    LogisticRegression = None  # type: ignore[assignment,misc]
    roc_auc_score = None  # type: ignore[assignment,misc]
    StratifiedGroupKFold = None  # type: ignore[assignment,misc]
    MLPClassifier = None  # type: ignore[assignment,misc]
    make_pipeline = None  # type: ignore[assignment,misc]
    StandardScaler = None  # type: ignore[assignment,misc]

warnings.filterwarnings("ignore")

SCREEN_W = 1080.0
SCREEN_H = 2460.0

# Touchalytics phones (Nexus 1, Nexus S, Galaxy S, Droid Incredible): 480x800 hdpi (1.5x)
# Android MotionEvent coordinates in data.csv are reported in dp: 320x533 portrait, 533x320 landscape.
TOUCHALYTICS_PHONE_DIMS: dict[int, tuple[float, float]] = {
    0: (320.0, 533.0),
    1: (320.0, 533.0),
    2: (320.0, 533.0),
    3: (320.0, 533.0),
    4: (320.0, 533.0),
}


@dataclass
class EvalSample:
    t_ms: float
    action: int  # 0=DOWN, 2=MOVE, 1=UP
    x: float
    y: float
    pressure: float
    size: float
    touch_major: float = 0.0
    touch_minor: float = 0.0
    device_id: int = 3
    flags: int = 0
    is_virtual: bool = False
    history_size: int = 0
    tool_type: int = 1


@dataclass
class EvalStroke:
    user_id: str
    session_id: str
    samples: list[EvalSample]
    source: str  # "human" | "bot"
    dataset: str = "unknown"
    direction: str = "unknown"
    width: float = SCREEN_W
    height: float = SCREEN_H


def is_eval_user(user_id: str) -> bool:
    """Deterministic 50/50 split: True = sealed held-out evaluation human."""
    return (hashlib.sha256(user_id.encode("utf-8")).digest()[0] % 2) == 1


def classify_direction(dx: float, dy: float) -> str:
    if abs(dx) < 1e-6 and abs(dy) < 1e-6:
        return "tap"
    ang = math.degrees(math.atan2(dy, dx))
    if -45.0 <= ang < 45.0:
        return "right"
    if 45.0 <= ang < 135.0:
        return "down"
    if -135.0 <= ang < -45.0:
        return "up"
    return "left"


def _load_bioident_devices(base: Path) -> dict[int, tuple[float, float]]:
    devices: dict[int, tuple[float, float]] = {}
    with (base / "devices.csv").open(encoding="utf-8") as f:
        for row in csv.DictReader(f):
            w_s, h_s = row["resolution"].split("x")
            devices[int(row["device_id"])] = (float(w_s), float(h_s))
    return devices


def _build_eval_stroke(
    uid: str,
    sid: str,
    dataset: str,
    w_eff: float,
    h_eff: float,
    pts: list[tuple[float, int, float, float, float, float]],
    *,
    min_pts: int = 5,
    min_disp_px: float = 80.0,
) -> EvalStroke | None:
    if len(pts) < min_pts:
        return None
    t0 = pts[0][0]
    dur = pts[-1][0] - t0
    if dur < 40.0 or dur > 2500.0:
        return None
    ts = [pt[0] - t0 for pt in pts]
    if any(ts[i + 1] < ts[i] for i in range(len(ts) - 1)):
        return None
    sx = SCREEN_W / max(1.0, w_eff)
    sy = SCREEN_H / max(1.0, h_eff)
    xs = [max(0.0, min(SCREEN_W - 1.0, pt[2] * sx)) for pt in pts]
    ys = [max(0.0, min(SCREEN_H - 1.0, pt[3] * sy)) for pt in pts]
    dx = xs[-1] - xs[0]
    dy = ys[-1] - ys[0]
    if math.hypot(dx, dy) < min_disp_px:
        return None
    samples: list[EvalSample] = []
    for i, pt in enumerate(pts):
        p = max(0.001, min(1.5, pt[4]))
        a = max(0.001, min(1.5, pt[5]))
        tmaj = round(min(1.0, a) * 100.0, 2)
        samples.append(
            EvalSample(
                t_ms=ts[i],
                action=pt[1],
                x=xs[i],
                y=ys[i],
                pressure=p,
                size=a,
                touch_major=tmaj,
                touch_minor=round(tmaj * 0.88, 2),
            )
        )
    return EvalStroke(
        user_id=uid,
        session_id=sid,
        samples=samples,
        source="human",
        dataset=dataset,
        direction=classify_direction(dx, dy),
        width=SCREEN_W,
        height=SCREEN_H,
    )


def load_real_human_strokes(
    dataset: str,
    *,
    eval_only: bool = True,
    max_strokes_per_user: int = 80,
    min_pts: int = 5,
    seed: int = 2026,
) -> list[EvalStroke]:
    """Load real human strokes from BioIdent or Touchalytics.

    When `eval_only=True`, strictly loads ONLY odd-hash sealed users.
    Per-user stroke selection uses uniform deterministic sampling when a user
    exceeds `max_strokes_per_user`, avoiding early-session bias.
    """
    base_dir = DATA_ROOT / "data" / "detect" / "datasets"
    by_user: dict[str, list[EvalStroke]] = {}

    if dataset == "bioident":
        bio_dir = base_dir / "bioident"
        devices = _load_bioident_devices(bio_dir)
        cur_pts: list[tuple[float, int, float, float, float, float]] = []
        cur_meta: tuple[str, str, float, float] | None = None
        with (bio_dir / "rawdata.csv").open(encoding="utf-8") as f:
            r = csv.reader(f)
            next(r)
            for row in r:
                if len(row) < 10:
                    continue
                try:
                    dev = int(row[0])
                    uid = f"bio_{int(row[1])}"
                    doc = row[2]
                    t = float(row[3])
                    act = int(row[4])
                    ori = int(row[5])
                    x = float(row[6])
                    y = float(row[7])
                    p = float(row[8])
                    a = float(row[9])
                except ValueError:
                    continue
                if eval_only and not is_eval_user(uid):
                    continue
                if not eval_only and is_eval_user(uid):
                    continue
                w0, h0 = devices.get(dev, (720.0, 1280.0))
                # BioIdent: orient==1 is landscape, orient==2 is portrait.
                w_eff, h_eff = (max(w0, h0), min(w0, h0)) if ori == 1 else (min(w0, h0), max(w0, h0))
                if act == 0:
                    cur_pts = [(t, act, x, y, p, a)]
                    cur_meta = (uid, f"{uid}_d{doc}_dev{dev}", w_eff, h_eff)
                elif cur_meta is not None and cur_meta[0] == uid:
                    cur_pts.append((t, act, x, y, p, a))
                    if act == 1:
                        st = _build_eval_stroke(
                            cur_meta[0], cur_meta[1], "bioident", cur_meta[2], cur_meta[3],
                            cur_pts, min_pts=min_pts,
                        )
                        if st is not None:
                            by_user.setdefault(uid, []).append(st)
                        cur_pts = []
                        cur_meta = None

    elif dataset == "touchalytics":
        ta_csv = base_dir / "touchalytics" / "data" / "data.csv"
        cur_pts = []
        cur_meta = None
        with ta_csv.open(encoding="utf-8") as f:
            r = csv.reader(f)
            for row in r:
                if len(row) < 11:
                    continue
                try:
                    phone = int(row[0])
                    uid = f"ta_{int(row[1])}"
                    doc = row[2]
                    t = float(row[3])
                    act = int(row[4])
                    ori = int(row[5])
                    x = float(row[6])
                    y = float(row[7])
                    p = float(row[8])
                    a = float(row[9])
                except ValueError:
                    continue
                if eval_only and not is_eval_user(uid):
                    continue
                if not eval_only and is_eval_user(uid):
                    continue
                w0, h0 = TOUCHALYTICS_PHONE_DIMS.get(phone, (320.0, 533.0))
                # Touchalytics: orient==1 is portrait (320x533), orient==2 is landscape (533x320).
                w_eff, h_eff = (h0, w0) if ori == 2 else (w0, h0)
                if act == 0:
                    cur_pts = [(t, act, x, y, p, a)]
                    cur_meta = (uid, f"{uid}_d{doc}_ph{phone}", w_eff, h_eff)
                elif cur_meta is not None and cur_meta[0] == uid:
                    cur_pts.append((t, act, x, y, p, a))
                    if act == 1:
                        st = _build_eval_stroke(
                            cur_meta[0], cur_meta[1], "touchalytics", cur_meta[2], cur_meta[3],
                            cur_pts, min_pts=min_pts,
                        )
                        if st is not None:
                            by_user.setdefault(uid, []).append(st)
                        cur_pts = []
                        cur_meta = None
    else:
        raise ValueError(f"Unknown dataset: {dataset}")

    rng = np.random.default_rng(seed)
    strokes: list[EvalStroke] = []
    for uid in sorted(by_user):
        u_strokes = by_user[uid]
        if len(u_strokes) > max_strokes_per_user:
            idx = sorted(rng.choice(len(u_strokes), size=max_strokes_per_user, replace=False).tolist())
            u_strokes = [u_strokes[i] for i in idx]
        strokes.extend(u_strokes)
    return strokes


def simulate_legacy_robotapp_strokes(n_users: int = 20, strokes_per_user: int = 60, seed: int = 42) -> list[EvalStroke]:
    """Simulate legacy `robotapp/human.py` Bezier swipes through UiAutomator2/adb."""
    from robotapp.human import Humanizer

    h = Humanizer(seed=seed)
    strokes: list[EvalStroke] = []
    for u in range(n_users):
        uid = f"legacy_u{u}"
        for k in range(strokes_per_user):
            sid = f"{uid}_s{k // 20}"
            plan = h.feed_swipe(int(SCREEN_W), int(SCREEN_H))
            step_ms = 5.0
            raw: list[EvalSample] = []
            t = 0.0
            pts = plan.points
            seg_steps = max(1, int(plan.segment_steps))
            raw.append(EvalSample(0.0, 0, float(pts[0][0]), float(pts[0][1]), 1.0, 0.0, 0.0, 0.0, device_id=0))
            for seg_i in range(len(pts) - 1):
                x0, y0 = pts[seg_i]
                x1, y1 = pts[seg_i + 1]
                for s in range(1, seg_steps + 1):
                    frac = s / seg_steps
                    t += step_ms
                    raw.append(
                        EvalSample(
                            t, 2,
                            float(round(x0 + (x1 - x0) * frac)),
                            float(round(y0 + (y1 - y0) * frac)),
                            1.0, 0.0, 0.0, 0.0, device_id=0,
                        )
                    )
            t += step_ms
            raw.append(EvalSample(t, 1, float(pts[-1][0]), float(pts[-1][1]), 1.0, 0.0, 0.0, 0.0, device_id=0))
            # Subsample to 60 Hz VSYNC delivery so even timing isn't trivially 5ms
            delivered = [raw[0]]
            last_t = 0.0
            for s in raw[1:-1]:
                if s.t_ms - last_t >= 16.0:
                    delivered.append(s)
                    last_t = s.t_ms
            delivered.append(raw[-1])
            dx = delivered[-1].x - delivered[0].x
            dy = delivered[-1].y - delivered[0].y
            strokes.append(
                EvalStroke(
                    user_id=uid, session_id=sid, samples=delivered,
                    source="bot", dataset="legacy", direction=classify_direction(dx, dy),
                )
            )
    return strokes


def extract_features(
    stroke: EvalStroke,
    *,
    with_metadata: bool = True,
    feature_mode: str | None = None,
) -> tuple[np.ndarray, list[str]]:
    """Extract adversarial features.

    `feature_mode`:
      - `"kinematics_only"` (`x, y, t` only — 60 features)
      - `"pressure_and_kinematics"` (`x, y, t, pressure` — 76 features; for Infinix UHID where `size == 0`)
      - `"with_metadata"` (`x, y, t, pressure, size, subpixel` — 97 features)
    """
    mode = feature_mode if feature_mode is not None else ("with_metadata" if with_metadata else "kinematics_only")
    pts = stroke.samples
    w = stroke.width or SCREEN_W
    h = stroke.height or SCREEN_H
    ts = np.array([s.t_ms for s in pts], dtype=np.float64)
    xs = np.array([s.x for s in pts], dtype=np.float64)
    ys = np.array([s.y for s in pts], dtype=np.float64)
    ps = np.array([s.pressure for s in pts], dtype=np.float64)
    sz = np.array([s.size for s in pts], dtype=np.float64)

    n = len(pts)
    dur = max(1.0, float(ts[-1] - ts[0]))
    dts = np.diff(ts)
    dt_pos = np.maximum(dts, 0.5)
    dxs = np.diff(xs)
    dys = np.diff(ys)
    ds = np.hypot(dxs, dys)
    arc_len = float(np.sum(ds))
    disp = float(math.hypot(xs[-1] - xs[0], ys[-1] - ys[0]))
    straightness = disp / max(1e-6, arc_len)

    up_same_xy = float(abs(xs[-1] - xs[-2]) < 1e-4 and abs(ys[-1] - ys[-2]) < 1e-4) if n >= 2 else 0.0

    speed = ds / dt_pos
    v_mean = float(np.mean(speed))
    v_std = float(np.std(speed))
    v_max = float(np.max(speed))
    v_p25 = float(np.percentile(speed, 25))
    v_p50 = float(np.percentile(speed, 50))
    v_p75 = float(np.percentile(speed, 75))
    v_skew = float(np.mean(((speed - v_mean) / v_std) ** 3)) if v_std > 1e-9 else 0.0

    acc = np.diff(speed) / np.maximum(dt_pos[1:], 0.5) if len(speed) >= 2 else np.array([0.0])
    jerk = np.diff(acc) / np.maximum(dt_pos[2:], 0.5) if len(acc) >= 2 else np.array([0.0])

    peak_idx = int(np.argmax(speed))
    t_peak_frac = float((ts[peak_idx] - ts[0]) / dur)

    ux = (xs[-1] - xs[0]) / max(1e-6, disp)
    uy = (ys[-1] - ys[0]) / max(1e-6, disp)
    perp = -(xs - xs[0]) * uy + (ys - ys[0]) * ux
    perp_norm = perp / max(1.0, disp)
    perp_abs_max = float(np.max(np.abs(perp_norm)))
    perp_signed_mean = float(np.mean(perp_norm))
    perp_std = float(np.std(perp_norm))
    perp_peak_t = float((ts[int(np.argmax(np.abs(perp_norm)))] - ts[0]) / dur)

    angles = np.arctan2(dys, dxs)
    d_ang = np.diff(angles)
    d_ang = (d_ang + math.pi) % (2.0 * math.pi) - math.pi
    abs_d_ang = np.abs(d_ang) if len(d_ang) > 0 else np.array([0.0])

    if n >= 4:
        micro_jit = np.hypot(np.diff(xs, 2), np.diff(ys, 2))
        jit_mean, jit_std = float(np.mean(micro_jit)), float(np.std(micro_jit))
    else:
        jit_mean, jit_std = 0.0, 0.0

    u_pts = (ts - ts[0]) / dur
    u_mid = (u_pts[:-1] + u_pts[1:]) * 0.5
    grid32 = np.linspace(0.0, 1.0, 32)
    perp_32 = np.interp(grid32, u_pts, perp_norm)
    perp_detrend = perp_32 - np.mean(perp_32)
    fft_mag = np.abs(np.fft.rfft(perp_detrend)) ** 2
    fft_sum = float(np.sum(fft_mag[1:])) + 1e-12
    spec_low = float(np.sum(fft_mag[1:4]) / fft_sum)
    spec_mid = float(np.sum(fft_mag[4:9]) / fft_sum)
    spec_high = float(np.sum(fft_mag[9:]) / fft_sum)
    freqs = np.arange(1, len(fft_mag), dtype=np.float64)
    spec_centroid = float(np.sum(freqs * fft_mag[1:]) / fft_sum)

    v_norm = speed / max(1e-6, v_mean)
    v_prof = np.interp(np.linspace(0.1, 0.9, 5), u_mid, v_norm) if len(u_mid) >= 2 else np.ones(5)

    dt0 = float(dts[0])
    dt_last = float(dts[-1])
    dt_mid = dts[1:-1] if len(dts) > 2 else dts
    dt_med = float(np.median(dt_mid))
    dt_std = float(np.std(dt_mid))
    dt_iqr = float(np.percentile(dt_mid, 75) - np.percentile(dt_mid, 25))
    dt_min = float(np.min(dt_mid))
    dt_max = float(np.max(dt_mid))
    dt_zero_frac = float(np.mean(dts <= 1.0))
    dt_int_frac = float(np.mean(np.abs(dts - np.round(dts)) < 1e-4))
    if len(dt_mid) >= 3 and float(np.std(dt_mid[:-1])) > 1e-9 and float(np.std(dt_mid[1:])) > 1e-9:
        dt_ac1 = float(np.corrcoef(dt_mid[:-1], dt_mid[1:])[0, 1])
    else:
        dt_ac1 = 0.0

    zero_move_frac = float(np.mean(ds < 0.5))

    feats: list[float] = [
        dur, float(n), disp, arc_len, straightness,
        xs[0] / w, ys[0] / h, xs[-1] / w, ys[-1] / h,
        (xs[-1] - xs[0]) / w, (ys[-1] - ys[0]) / h,
        math.atan2(ys[-1] - ys[0], xs[-1] - xs[0]),
        dt0, dt_last, dt_med, dt_std, dt_iqr, dt_min, dt_max,
        dt_zero_frac, dt0 / max(1.0, dt_med), dt_last / max(1.0, dt_med),
        dt_ac1, dt_int_frac,
        v_mean, v_std, v_max, v_p25, v_p50, v_p75, v_skew,
        float(speed[0] / max(1e-6, v_mean)), float(speed[-1] / max(1e-6, v_mean)),
        t_peak_frac,
        float(np.mean(np.abs(acc))), float(np.std(acc)), float(np.max(np.abs(acc))),
        float(np.mean(np.abs(jerk))), float(np.std(jerk)), float(np.max(np.abs(jerk))),
        perp_abs_max, perp_signed_mean, perp_std, perp_peak_t,
        float(np.mean(abs_d_ang)), float(np.std(abs_d_ang)), float(np.max(abs_d_ang)),
        jit_mean, jit_std,
        spec_low, spec_mid, spec_high, spec_centroid,
        zero_move_frac, up_same_xy,
        *v_prof.tolist(),
    ]
    names: list[str] = [
        "dur", "n_pts", "disp", "arc_len", "straightness",
        "x0_n", "y0_n", "x1_n", "y1_n", "dx_n", "dy_n", "net_angle",
        "dt0", "dt_last", "dt_med", "dt_std", "dt_iqr", "dt_min", "dt_max",
        "dt_zero_frac", "dt0_ratio", "dt_last_ratio", "dt_ac1", "dt_int_frac",
        "v_mean", "v_std", "v_max", "v_p25", "v_p50", "v_p75", "v_skew",
        "v_start_rel", "v_end_rel", "t_peak_frac",
        "acc_abs_mean", "acc_std", "acc_abs_max",
        "jerk_abs_mean", "jerk_std", "jerk_abs_max",
        "perp_abs_max", "perp_signed_mean", "perp_std", "perp_peak_t",
        "dang_mean", "dang_std", "dang_max",
        "jit_mean", "jit_std",
        "spec_low", "spec_mid", "spec_high", "spec_centroid",
        "zero_move_frac", "up_same_xy",
        "v_u1", "v_u3", "v_u5", "v_u7", "v_u9",
    ]

    if mode in ("with_metadata", "pressure_and_kinematics"):
        dp = np.diff(ps)
        p_std = float(np.std(ps))
        p_prof = np.interp(np.linspace(0.0, 1.0, 5), u_pts, ps)
        up_same_p = float(abs(ps[-1] - ps[-2]) < 1e-6) if n >= 2 else 0.0
        nz_dp = np.abs(dp)[np.abs(dp) > 1e-5]
        p_min_step = float(np.min(nz_dp)) if len(nz_dp) > 0 else 0.0
        p_mid = (ps[:-1] + ps[1:]) * 0.5
        pv_corr = float(np.corrcoef(p_mid, speed)[0, 1]) if (float(np.std(p_mid)) > 1e-9 and v_std > 1e-9) else 0.0

        feats.extend([
            float(np.mean(ps)), p_std, float(np.max(ps) - np.min(ps)),
            float(np.mean(np.abs(dp))), float(np.mean(np.abs(dp) > 1e-5)),
            float(ps[0]), float(ps[-1]), float(ps[-1] - ps[0]),
            up_same_p, p_min_step,
            *p_prof.tolist(),
            pv_corr, float(p_std <= 1e-9),
        ])
        names.extend([
            "p_mean", "p_std", "p_range", "dp_abs_mean", "dp_nonzero_frac",
            "p_start", "p_end", "p_delta", "up_same_p", "p_min_step",
            "p_q0", "p_q25", "p_q50", "p_q75", "p_q100",
            "pv_corr", "p_const",
        ])

    if mode == "with_metadata":
        subpix_x = float(np.mean(np.abs(xs - np.round(xs)) > 1e-4))
        subpix_y = float(np.mean(np.abs(ys - np.round(ys)) > 1e-4))
        subpix_any = float(np.mean((np.abs(xs - np.round(xs)) > 1e-4) | (np.abs(ys - np.round(ys)) > 1e-4)))

        da = np.diff(sz)
        s_std = float(np.std(sz))
        p_std = float(np.std(ps))
        s_prof = np.interp(np.linspace(0.0, 1.0, 5), u_pts, sz)
        up_same_s = float(abs(sz[-1] - sz[-2]) < 1e-6) if n >= 2 else 0.0
        nz_da = np.abs(da)[np.abs(da) > 1e-5]
        s_min_step = float(np.min(nz_da)) if len(nz_da) > 0 else 0.0
        pa_corr = float(np.corrcoef(ps, sz)[0, 1]) if (p_std > 1e-9 and s_std > 1e-9) else 0.0

        feats.extend([
            subpix_x, subpix_y, subpix_any,
            float(np.mean(sz)), s_std, float(np.max(sz) - np.min(sz)),
            float(np.mean(np.abs(da))), float(np.mean(np.abs(da) > 1e-5)),
            float(sz[0]), float(sz[-1]), float(sz[-1] - sz[0]),
            up_same_s, s_min_step,
            *s_prof.tolist(),
            pa_corr, float(s_std <= 1e-9),
        ])
        names.extend([
            "subpix_x", "subpix_y", "subpix_any",
            "s_mean", "s_std", "s_range", "ds_abs_mean", "ds_nonzero_frac",
            "s_start", "s_end", "s_delta", "up_same_s", "s_min_step",
            "s_q0", "s_q25", "s_q50", "s_q75", "s_q100",
            "pa_corr", "s_const",
        ])

    arr = np.nan_to_num(np.array(feats, dtype=np.float64), nan=0.0, posinf=0.0, neginf=0.0)
    return arr, names


def extract_raw_sequence(
    stroke: EvalStroke,
    *,
    with_metadata: bool = True,
    feature_mode: str | None = None,
    n_points: int = 32,
) -> np.ndarray:
    """32-point resampled raw sequence `(x_n, y_n, vx, vy, ax, ay, [pressure], [size], dt)`."""
    mode = feature_mode if feature_mode is not None else ("with_metadata" if with_metadata else "kinematics_only")
    pts = stroke.samples
    w = stroke.width or SCREEN_W
    h = stroke.height or SCREEN_H
    ts = np.array([s.t_ms for s in pts], dtype=np.float64)
    xs = np.array([s.x / w for s in pts], dtype=np.float64)
    ys = np.array([s.y / h for s in pts], dtype=np.float64)
    ps = np.array([s.pressure for s in pts], dtype=np.float64)
    sz = np.array([s.size for s in pts], dtype=np.float64)

    n = len(pts)
    idx_src = np.linspace(0.0, 1.0, n)
    idx_dst = np.linspace(0.0, 1.0, n_points)
    x_r = np.interp(idx_dst, idx_src, xs)
    y_r = np.interp(idx_dst, idx_src, ys)
    t_r = np.interp(idx_dst, idx_src, ts)

    dts_orig = np.diff(ts)
    dt_pad = np.concatenate([[dts_orig[0]], dts_orig]) if len(dts_orig) > 0 else np.zeros(n)
    dt_r = np.interp(idx_dst, idx_src, dt_pad)

    dt_step = np.maximum(np.gradient(t_r), 0.5)
    vx = np.gradient(x_r) / dt_step
    vy = np.gradient(y_r) / dt_step
    ax = np.gradient(vx) / dt_step
    ay = np.gradient(vy) / dt_step

    if mode == "with_metadata":
        p_r = np.interp(idx_dst, idx_src, ps)
        s_r = np.interp(idx_dst, idx_src, sz)
        seq = np.stack([x_r, y_r, vx, vy, ax, ay, p_r, s_r, dt_r], axis=-1)
    elif mode == "pressure_and_kinematics":
        p_r = np.interp(idx_dst, idx_src, ps)
        seq = np.stack([x_r, y_r, vx, vy, ax, ay, p_r, dt_r], axis=-1)
    else:
        seq = np.stack([x_r, y_r, vx, vy, ax, ay, dt_r], axis=-1)
    return np.nan_to_num(seq.reshape(-1), nan=0.0, posinf=0.0, neginf=0.0)


def stroke_to_diversity_vec(stroke: EvalStroke, n_points: int = 32) -> np.ndarray:
    """Normalized 32-point `(x_n, y_n, t_n, p, s)` vector (160-D) for NN non-replay checks."""
    pts = stroke.samples
    w = stroke.width or SCREEN_W
    h = stroke.height or SCREEN_H
    ts = np.array([s.t_ms for s in pts], dtype=np.float64)
    dur = max(1.0, float(ts[-1] - ts[0]))
    t_n = (ts - ts[0]) / dur
    x_n = np.array([s.x / w for s in pts], dtype=np.float64)
    y_n = np.array([s.y / h for s in pts], dtype=np.float64)
    p = np.array([s.pressure for s in pts], dtype=np.float64)
    s = np.array([s.size for s in pts], dtype=np.float64)
    src = np.linspace(0.0, 1.0, len(pts))
    dst = np.linspace(0.0, 1.0, n_points)
    vec = np.stack(
        [
            np.interp(dst, src, x_n),
            np.interp(dst, src, y_n),
            np.interp(dst, src, t_n),
            np.interp(dst, src, p),
            np.interp(dst, src, s),
        ],
        axis=-1,
    ).reshape(-1)
    return np.nan_to_num(vec, nan=0.0, posinf=0.0, neginf=0.0)


def evaluate_suite(
    human_strokes: list[EvalStroke],
    bot_strokes: list[EvalStroke],
    *,
    with_metadata: bool = True,
    feature_mode: str | None = None,
    label: str = "eval",
    seed: int = 12345,
) -> dict[str, Any]:
    """Run all 6 adversaries with strict user_id-grouped 5-fold StratifiedGroupKFold."""
    mode = feature_mode if feature_mode is not None else ("with_metadata" if with_metadata else "kinematics_only")
    n = min(len(human_strokes), len(bot_strokes))
    rng = np.random.default_rng(seed)
    h_idx = rng.choice(len(human_strokes), size=n, replace=False) if len(human_strokes) > n else np.arange(len(human_strokes))
    b_idx = rng.choice(len(bot_strokes), size=n, replace=False) if len(bot_strokes) > n else np.arange(len(bot_strokes))
    selected = [human_strokes[i] for i in h_idx] + [bot_strokes[i] for i in b_idx]

    X_tab_list = []
    X_seq_list = []
    y_list = []
    u_groups = []
    s_groups = []
    feat_names: list[str] = []
    for st in selected:
        f, feat_names = extract_features(st, feature_mode=mode)
        X_tab_list.append(f)
        X_seq_list.append(extract_raw_sequence(st, feature_mode=mode))
        y_list.append(0 if st.source == "human" else 1)
        u_groups.append(st.user_id)
        s_groups.append(st.session_id)

    X_tab = np.vstack(X_tab_list)
    X_seq = np.vstack(X_seq_list)
    y = np.array(y_list, dtype=int)
    users = np.array(u_groups)
    sessions = np.array(s_groups)

    n_u0 = len(set(users[y == 0]))
    n_u1 = len(set(users[y == 1]))
    n_splits = min(5, n_u0, n_u1)
    if n_splits < 2:
        raise ValueError(f"Need >=2 users per class for StratifiedGroupKFold (got {n_u0}, {n_u1})")

    models: dict[str, tuple[str, Callable[[], Any]]] = {
        "LightGBM": (
            "tab",
            lambda: LGBMClassifier(
                n_estimators=200, learning_rate=0.05, num_leaves=31,
                subsample_for_bin=20000, random_state=42, verbose=-1, n_jobs=4,
            ),
        ),
        "RandomForest": (
            "tab",
            lambda: RandomForestClassifier(
                n_estimators=200, max_depth=14, random_state=42, n_jobs=4,
            ),
        ),
        "ExtraTrees": (
            "tab",
            lambda: ExtraTreesClassifier(
                n_estimators=200, max_depth=14, random_state=42, n_jobs=4,
            ),
        ),
        "LogReg": (
            "tab",
            lambda: make_pipeline(
                StandardScaler(), LogisticRegression(max_iter=500, C=1.0, random_state=42)
            ),
        ),
        "MLP": (
            "tab",
            lambda: make_pipeline(
                StandardScaler(), MLPClassifier(hidden_layer_sizes=(128, 64), max_iter=120, random_state=42)
            ),
        ),
        "RawSeq-LGBM": (
            "seq",
            lambda: LGBMClassifier(
                n_estimators=200, learning_rate=0.05, num_leaves=31,
                subsample_for_bin=20000, random_state=42, verbose=-1, n_jobs=4,
            ),
        ),
    }

    sgkf = StratifiedGroupKFold(n_splits=n_splits)
    splits = list(sgkf.split(X_tab, y, users))

    stroke_aucs: dict[str, float] = {}
    user_aucs: dict[str, float] = {}
    session_aucs: dict[str, float] = {}
    lgb_importances = np.zeros(X_tab.shape[1], dtype=np.float64)

    for mname, (kind, factory) in models.items():
        X_cur = X_tab if kind == "tab" else X_seq
        oof = np.zeros(len(y), dtype=np.float64)
        for tr, te in splits:
            clf = factory()
            clf.fit(X_cur[tr], y[tr])
            oof[te] = clf.predict_proba(X_cur[te])[:, 1]
            if mname == "LightGBM":
                lgb_importances += clf.feature_importances_
        stroke_aucs[mname] = float(roc_auc_score(y, oof))

        # User-level aggregation (strictest)
        u_probs: dict[str, list[float]] = {}
        u_true: dict[str, int] = {}
        for g, pv, yt in zip(users, oof, y):
            u_probs.setdefault(str(g), []).append(float(pv))
            u_true[str(g)] = int(yt)
        uy = np.array([u_true[k] for k in u_probs])
        up = np.array([float(np.mean(u_probs[k])) for k in u_probs])
        user_aucs[mname] = float(roc_auc_score(uy, up))

        # Session-level aggregation
        s_probs: dict[str, list[float]] = {}
        s_true: dict[str, int] = {}
        for g, pv, yt in zip(sessions, oof, y):
            s_probs.setdefault(str(g), []).append(float(pv))
            s_true[str(g)] = int(yt)
        sy = np.array([s_true[k] for k in s_probs])
        sp = np.array([float(np.mean(s_probs[k])) for k in s_probs])
        session_aucs[mname] = float(roc_auc_score(sy, sp))

    top_idx = np.argsort(-lgb_importances)[:15]
    top_feats = [(feat_names[i], round(float(lgb_importances[i]), 1)) for i in top_idx]
    return {
        "label": label,
        "n_per_class": n,
        "n_users": (n_u0, n_u1),
        "n_features": X_tab.shape[1],
        "with_metadata": with_metadata,
        "stroke_aucs": {k: round(v, 4) for k, v in stroke_aucs.items()},
        "max_stroke_auc": round(max(stroke_aucs.values()), 4),
        "session_aucs": {k: round(v, 4) for k, v in session_aucs.items()},
        "max_session_auc": round(max(session_aucs.values()), 4),
        "user_aucs": {k: round(v, 4) for k, v in user_aucs.items()},
        "max_user_auc": round(max(user_aucs.values()), 4),
        "top_lgb_features": top_feats,
    }


def human_vs_human_sanity(
    human_strokes: list[EvalStroke],
    *,
    with_metadata: bool = True,
    seed: int = 777,
    label: str = "SANITY_Human_vs_Human",
) -> dict[str, Any]:
    """Split sealed held-out humans randomly by user_id into two disjoint halves."""
    users = sorted({s.user_id for s in human_strokes})
    rng = np.random.default_rng(seed)
    rng.shuffle(users)
    half = set(users[: len(users) // 2])
    g0 = [
        EvalStroke(s.user_id, s.session_id, s.samples, "human", s.dataset, s.direction, s.width, s.height)
        for s in human_strokes
        if s.user_id in half
    ]
    g1 = [
        EvalStroke(s.user_id, s.session_id, s.samples, "bot", s.dataset, s.direction, s.width, s.height)
        for s in human_strokes
        if s.user_id not in half
    ]
    return evaluate_suite(g0, g1, with_metadata=with_metadata, label=label, seed=seed)


def compute_non_replay_diversity(
    syn_strokes: list[EvalStroke],
    template_path: Path,
    *,
    dataset: str | None = None,
) -> dict[str, Any]:
    """Compute nearest-neighbor L2 distances from every synthetic stroke to ALL training templates."""
    with gzip.open(template_path, "rt", encoding="utf-8") as f:
        bank = json.load(f)

    # Reconstruct normalized 32-point (x_n, y_n, t_n, p, s) vectors for every stored training template
    train_vecs: list[np.ndarray] = []
    dst = np.linspace(0.0, 1.0, 32)
    datasets_data = bank.get("datasets", {})
    target_ds = [dataset] if (dataset and dataset in datasets_data) else list(datasets_data.keys())

    for ds_name in target_ds:
        ds_obj = datasets_data[ds_name]
        devs = ds_obj.get("devices", {})
        for st in ds_obj.get("templates", []):
            if "pts" in st:
                arr = np.array(st["pts"], dtype=np.float64)
                ts = arr[:, 0]
                xns = arr[:, 1]
                yns = arr[:, 2]
                ps = arr[:, 3]
                as_ = arr[:, 4]
            else:
                dts = np.array(st["dt"], dtype=np.float64)
                ts = np.cumsum(dts)
                if "xp" in st:
                    xns = np.array(st["xp"], dtype=np.float64) / SCREEN_W
                    yns = np.array(st["yp"], dtype=np.float64) / SCREEN_H
                else:
                    xns = np.array(st["x"], dtype=np.float64)
                    yns = np.array(st["y"], dtype=np.float64)
                dprof = devs[str(st["d"])]
                pl = dprof["p_levels"]
                al = dprof["a_levels"]
                ps = np.array([pl[i] for i in st["pi"]], dtype=np.float64)
                as_ = np.array([al[i] for i in st["ai"]], dtype=np.float64)
            dur = max(1.0, float(ts[-1] - ts[0]))
            t_n = (ts - ts[0]) / dur
            src = np.linspace(0.0, 1.0, len(ts))
            vec = np.stack(
                [
                    np.interp(dst, src, xns),
                    np.interp(dst, src, yns),
                    np.interp(dst, src, t_n),
                    np.interp(dst, src, ps),
                    np.interp(dst, src, as_),
                ],
                axis=-1,
            ).reshape(-1)
            train_vecs.append(vec)

    if not train_vecs:
        raise ValueError("No training templates found in template bank.")

    T = np.vstack(train_vecs)  # (N_train, 160)
    S = np.vstack([stroke_to_diversity_vec(st) for st in syn_strokes])  # (N_syn, 160)

    # Vectorized chunked squared Euclidean distances
    t_norm2 = np.sum(T * T, axis=1)  # (N_train,)
    min_l2 = np.empty(len(S), dtype=np.float64)
    chunk = 256
    for i in range(0, len(S), chunk):
        sc = S[i : i + chunk]
        s_norm2 = np.sum(sc * sc, axis=1, keepdims=True)
        d2 = np.maximum(0.0, s_norm2 + t_norm2[None, :] - 2.0 * (sc @ T.T))
        min_l2[i : i + chunk] = np.sqrt(np.min(d2, axis=1))

    # RMS L2 per coordinate (stricter metric than raw Euclidean L2 by factor sqrt(160)=12.65)
    min_rms = min_l2 / math.sqrt(S.shape[1])

    # Endpoint & duration uniqueness
    starts = {(round(st.samples[0].x, 1), round(st.samples[0].y, 1)) for st in syn_strokes}
    ends = {(round(st.samples[-1].x, 1), round(st.samples[-1].y, 1)) for st in syn_strokes}
    durs = {round(st.samples[-1].t_ms - st.samples[0].t_ms, 1) for st in syn_strokes}
    n_syn = max(1, len(syn_strokes))

    return {
        "n_syn": len(syn_strokes),
        "n_train_templates": len(T),
        "l2_min": round(float(np.min(min_l2)), 5),
        "l2_p05": round(float(np.percentile(min_l2, 5)), 5),
        "l2_median": round(float(np.median(min_l2)), 5),
        "l2_mean": round(float(np.mean(min_l2)), 5),
        "rms_min": round(float(np.min(min_rms)), 5),
        "rms_p05": round(float(np.percentile(min_rms, 5)), 5),
        "rms_median": round(float(np.median(min_rms)), 5),
        "exact_dupes_rms_lt_1e4": int(np.sum(min_rms < 1e-4)),
        "near_dupes_rms_lt_002": int(np.sum(min_rms < 0.02)),
        "near_dupes_l2_lt_002": int(np.sum(min_l2 < 0.02)),
        "unique_start_ratio": round(len(starts) / n_syn, 4),
        "unique_end_ratio": round(len(ends) / n_syn, 4),
        "unique_dur_count": len(durs),
        "pass_l2": bool(float(np.min(min_l2)) > 0.02 and float(np.median(min_l2)) > 0.08),
        "pass_rms_strict": bool(float(np.min(min_rms)) > 0.02 and float(np.median(min_rms)) > 0.08),
    }


def evaluate_live_jsonl(jsonl_path: Path, *, human_jsonl_path: Path | None = None) -> dict[str, Any]:
    """Score real Infinix X6815D MotionProbe JSONL captures against held-out humans (or a recorded human JSONL)."""
    from robotapp.touch_model import from_live_motion_probe

    parsed = from_live_motion_probe(jsonl_path, return_metadata=True)
    if not parsed:
        raise ValueError(f"No valid strokes parsed from {jsonl_path}")

    # Hardware flag checks
    hw_checks = {
        "n_strokes": len(parsed),
        "device_id_gt_0_rate": 0.0,
        "not_virtual_rate": 0.0,
        "flags_zero_rate": 0.0,
        "history_gt_0_rate": 0.0,
        "non_const_pressure_rate": 0.0,
        "non_const_size_rate": 0.0,
    }
    eval_live: list[EvalStroke] = []
    dir_counts: dict[str, int] = {}

    for idx, (stroke, meta) in enumerate(parsed):
        pts = stroke.samples
        if len(pts) < 5:
            continue
        ps = [s.pressure for s in pts]
        sz = [s.size for s in pts]
        hw_checks["device_id_gt_0_rate"] += float(meta.get("device_id", -1) > 0)
        hw_checks["not_virtual_rate"] += float(not bool(meta.get("is_virtual", True)))
        hw_checks["flags_zero_rate"] += float(int(meta.get("flags_max", 0)) == 0)
        hw_checks["history_gt_0_rate"] += float(int(meta.get("history_max", 0)) > 0)
        hw_checks["non_const_pressure_rate"] += float(np.std(ps) > 1e-6)
        hw_checks["non_const_size_rate"] += float(np.std(sz) > 1e-6)

        w = float(meta.get("width", SCREEN_W))
        h = float(meta.get("height", SCREEN_H))
        samples = [
            EvalSample(
                t_ms=s.t_ms,
                action=0 if i == 0 else (1 if i == len(pts) - 1 else 2),
                x=s.x * (SCREEN_W / w),
                y=s.y * (SCREEN_H / h),
                pressure=max(0.0, min(1.0, s.pressure)),
                size=max(0.0, min(1.0, s.size)),
                touch_major=s.touch_major,
                touch_minor=s.touch_minor,
                device_id=int(meta.get("device_id", 3)),
                flags=int(meta.get("flags_max", 0)),
                is_virtual=bool(meta.get("is_virtual", False)),
                history_size=int(meta.get("history_max", 0)),
            )
            for i, s in enumerate(pts)
        ]
        dx = samples[-1].x - samples[0].x
        dy = samples[-1].y - samples[0].y
        d = classify_direction(dx, dy)
        dir_counts[d] = dir_counts.get(d, 0) + 1
        uid = str(meta.get("user_id", f"live_u{idx // 10}"))
        sid = str(meta.get("session_id", f"live_s{idx // 10}"))
        eval_live.append(EvalStroke(uid, sid, samples, "bot", "live_probe", d, SCREEN_W, SCREEN_H))

    n_valid = max(1, len(eval_live))
    for k in list(hw_checks):
        if k.endswith("_rate"):
            hw_checks[k] = round(hw_checks[k] / n_valid, 4)
    hw_checks["valid_strokes"] = len(eval_live)
    hw_checks["directions"] = dir_counts
    # UHID on Infinix 4.19 kernel delivers positive deviceId, isVirtual=False, flags=0,
    # historySize>0, and dynamic pressure, while kernel HID single-touch leaves size=0.
    hw_checks["uhid_hardware_flags_pass"] = bool(
        hw_checks["device_id_gt_0_rate"] == 1.0
        and hw_checks["not_virtual_rate"] == 1.0
        and hw_checks["flags_zero_rate"] == 1.0
        and hw_checks["history_gt_0_rate"] > 0.0
        and hw_checks["non_const_pressure_rate"] > 0.8
    )
    hw_checks["all_hardware_flags_pass"] = bool(
        hw_checks["uhid_hardware_flags_pass"] and hw_checks["non_const_size_rate"] > 0.8
    )

    if human_jsonl_path is not None:
        h_parsed = from_live_motion_probe(human_jsonl_path, return_metadata=True)
        matched_humans = []
        for idx, (stroke, meta) in enumerate(h_parsed):
            pts = stroke.samples
            if len(pts) < 5:
                continue
            w = float(meta.get("width", SCREEN_W))
            h = float(meta.get("height", SCREEN_H))
            samples = [
                EvalSample(
                    t_ms=s.t_ms,
                    action=0 if i == 0 else (1 if i == len(pts) - 1 else 2),
                    x=s.x * (SCREEN_W / w),
                    y=s.y * (SCREEN_H / h),
                    pressure=max(0.0, min(1.0, s.pressure)),
                    size=max(0.0, min(1.0, s.size)),
                    touch_major=s.touch_major,
                    touch_minor=s.touch_minor,
                    device_id=int(meta.get("device_id", 3)),
                    flags=int(meta.get("flags_max", 0)),
                    is_virtual=bool(meta.get("is_virtual", False)),
                    history_size=int(meta.get("history_max", 0)),
                )
                for i, s in enumerate(pts)
            ]
            dx = samples[-1].x - samples[0].x
            dy = samples[-1].y - samples[0].y
            if math.hypot(dx, dy) < 80.0:
                continue
            d = classify_direction(dx, dy)
            blk = idx // 10
            matched_humans.append(EvalStroke(f"real_infinix_b{blk}", f"real_infinix_s{blk}", samples, "human", "infinix_human", d, SCREEN_W, SCREEN_H))
    else:
        # Load direction-matched held-out humans (BioIdent + Touchalytics) when local datasets exist.
        try:
            bio = load_real_human_strokes("bioident", eval_only=True, max_strokes_per_user=60)
            ta = load_real_human_strokes("touchalytics", eval_only=True, max_strokes_per_user=60)
            humans = bio + ta
        except FileNotFoundError:
            humans = []
        live_dirs = set(dir_counts.keys())
        matched_humans = [s for s in humans if s.direction in live_dirs] or humans

    out: dict[str, Any] = {"hardware_checks": hw_checks}
    live_users = {s.user_id for s in eval_live}
    if not matched_humans:
        out["note"] = "Local held-out human datasets not present; returning hardware checks only."
        out["top_z_score_deviations"] = []
        return out
    if len(eval_live) >= 10 and len(live_users) >= 2:
        out["eval_kinematics_only"] = evaluate_suite(
            matched_humans, eval_live, feature_mode="kinematics_only", label="LIVE_PROBE_KinematicsOnly"
        )
        out["eval_pressure_and_kinematics"] = evaluate_suite(
            matched_humans, eval_live, feature_mode="pressure_and_kinematics", label="LIVE_PROBE_PressureAndKin"
        )
        out["eval_with_metadata"] = evaluate_suite(
            matched_humans, eval_live, feature_mode="with_metadata", label="LIVE_PROBE_WithMeta"
        )
    else:
        h_feats = np.vstack([extract_features(s, feature_mode="pressure_and_kinematics")[0] for s in matched_humans[:1000]])
        l_feats, names = zip(*[extract_features(s, feature_mode="pressure_and_kinematics") for s in eval_live])
        L = np.vstack(l_feats)
        mu = np.mean(h_feats, axis=0)
        sd = np.maximum(np.std(h_feats, axis=0), 1e-6)
        z = np.abs(np.mean(L, axis=0) - mu) / sd
        top_z = sorted(zip(names[0], z.tolist()), key=lambda kv: -kv[1])[:12]
        out["note"] = "Fewer than 10 valid strokes or 2 user groups; returning pressure+kinematics z-score audit."
        out["top_z_score_deviations"] = [(k, round(v, 3)) for k, v in top_z]
    return out


def _evaluate_bioident_device_stratified(
    *,
    max_bio_per_user: int = 60,
    seed: int = 2026,
) -> dict[str, Any]:
    """Strictly user-disjoint, device-stratified 50/50 split on BioIdent (in-memory, zero leakage).

    Balances phone hardware (`primary_device`, `doc2_ratio`) across the 35 train users and
    36 sealed eval users so BioIdent is evaluated without finite-sample device-parity skew.
    Does NOT modify the shipped even-hash `robotapp/data/touch_templates.json.gz`.
    """
    import collections
    import random as _py_random
    from tools.build_touch_templates import _process_dataset
    from robotapp.touch_model import TouchSynthesizer

    bio_even = load_real_human_strokes("bioident", eval_only=False, max_strokes_per_user=max_bio_per_user, seed=seed)
    bio_odd = load_real_human_strokes("bioident", eval_only=True, max_strokes_per_user=max_bio_per_user, seed=seed)
    all_bio = bio_even + bio_odd

    # Group users by (primary_device, doc2_high) for balanced 50/50 user-disjoint split
    by_user: dict[str, list[EvalStroke]] = collections.defaultdict(list)
    for st in all_bio:
        by_user[st.user_id].append(st)

    strata: dict[tuple[str, int], list[str]] = collections.defaultdict(list)
    for uid in sorted(by_user):
        sts = by_user[uid]
        dev_c = collections.Counter(s.session_id.split("_dev")[-1] for s in sts)
        prim_dev = dev_c.most_common(1)[0][0]
        doc2_frac = sum(1 for s in sts if "_d2_" in s.session_id) / max(1, len(sts))
        strata[(prim_dev, int(doc2_frac >= 0.25))].append(uid)

    train_users: set[str] = set()
    eval_users: set[str] = set()
    toggle = 0
    for key in sorted(strata):
        u_list = sorted(strata[key], key=lambda u: hashlib.sha256(u.encode("utf-8")).hexdigest())
        for uid in u_list:
            if toggle % 2 == 0:
                train_users.add(uid)
            else:
                eval_users.add(uid)
            toggle += 1
    assert train_users.isdisjoint(eval_users), "User leakage in stratified BioIdent split!"

    # Build temporary in-memory BioIdent template bank strictly from `train_users` ONLY
    ds_obj, _ = _process_dataset(
        "bioident",
        max_templates_per_user=120,
        rng=_py_random.Random(seed + 77),
        allow_user=lambda uid: uid in train_users,
    )
    strat_bank = {"version": 2, "datasets": {"bioident": ds_obj}, "tap_priors": {}}

    real_train = [
        EvalStroke(s.user_id, s.session_id, s.samples, "bot", s.dataset, s.direction, s.width, s.height)
        for s in all_bio if s.user_id in train_users
    ]
    real_eval = [s for s in all_bio if s.user_id in eval_users]

    synth = TouchSynthesizer(seed=seed, template_bank=strat_bank)
    n_train_u = len(train_users)
    spu = max(1, round(len(real_eval) / max(1, n_train_u)))
    syn_raw = synth.synthesize_for_eval("bioident", n_users=n_train_u, strokes_per_user=spu, seed=seed + 303)
    syn_strokes = _convert_synth_strokes(syn_raw, "bioident")

    # Compute Non-Replay NN diversity strictly against the stratified train templates
    dst = np.linspace(0.0, 1.0, 32)
    devs = ds_obj["devices"]
    t_vecs = []
    for st in ds_obj["templates"]:
        ts = np.cumsum(np.array(st["dt"], dtype=np.float64))
        dur = max(1.0, float(ts[-1] - ts[0]))
        t_n = (ts - ts[0]) / dur
        xns = np.array(st["xp"], dtype=np.float64) / SCREEN_W
        yns = np.array(st["yp"], dtype=np.float64) / SCREEN_H
        pl = devs[str(st["d"])]["p_levels"]
        al = devs[str(st["d"])]["a_levels"]
        ps = np.array([pl[i] for i in st["pi"]], dtype=np.float64)
        as_ = np.array([al[i] for i in st["ai"]], dtype=np.float64)
        src = np.linspace(0.0, 1.0, len(ts))
        t_vecs.append(np.stack([np.interp(dst, src, xns), np.interp(dst, src, yns), np.interp(dst, src, t_n), np.interp(dst, src, ps), np.interp(dst, src, as_)], axis=-1).reshape(-1))
    T = np.vstack(t_vecs)
    S = np.vstack([stroke_to_diversity_vec(st) for st in syn_strokes])
    t_n2 = np.sum(T * T, axis=1)
    min_l2 = np.empty(len(S), dtype=np.float64)
    for i in range(0, len(S), 256):
        sc = S[i : i + 256]
        d2 = np.maximum(0.0, np.sum(sc * sc, axis=1, keepdims=True) + t_n2[None, :] - 2.0 * (sc @ T.T))
        min_l2[i : i + 256] = np.sqrt(np.min(d2, axis=1))

    return {
        "n_train_users": len(train_users),
        "n_eval_users": len(eval_users),
        "real_train_vs_eval_meta": evaluate_suite(real_eval, real_train, with_metadata=True, label="BioStrat_RealFloor_Meta", seed=seed),
        "real_train_vs_eval_kin": evaluate_suite(real_eval, real_train, with_metadata=False, label="BioStrat_RealFloor_Kin", seed=seed),
        "syn_vs_eval_meta": evaluate_suite(real_eval, syn_strokes, with_metadata=True, label="BioStrat_Syn_Meta", seed=seed),
        "syn_vs_eval_kin": evaluate_suite(real_eval, syn_strokes, with_metadata=False, label="BioStrat_Syn_Kin", seed=seed),
        "diversity": {
            "l2_min": round(float(np.min(min_l2)), 5),
            "l2_median": round(float(np.median(min_l2)), 5),
            "exact_dupes": int(np.sum(min_l2 < 1e-4)),
            "pass_l2": bool(float(np.min(min_l2)) > 0.02 and float(np.median(min_l2)) > 0.08),
        },
    }


def _convert_synth_strokes(raw_items: list[tuple[str, str, Any]], dataset: str) -> list[EvalStroke]:
    out: list[EvalStroke] = []
    for uid, sid, stroke in raw_items:
        pts = stroke.samples
        samples = [
            EvalSample(
                t_ms=s.t_ms,
                action=0 if i == 0 else (1 if i == len(pts) - 1 else 2),
                x=s.x,
                y=s.y,
                pressure=s.pressure,
                size=s.size,
                touch_major=s.touch_major,
                touch_minor=s.touch_minor,
            )
            for i, s in enumerate(pts)
        ]
        out.append(
            EvalStroke(
                user_id=uid,
                session_id=sid,
                samples=samples,
                source="bot",
                dataset=dataset,
                direction=stroke.direction,
                width=SCREEN_W,
                height=SCREEN_H,
            )
        )
    return out


def run_full_benchmark(
    *,
    sanity_only: bool = False,
    seed: int = 2026,
    max_bio_per_user: int = 60,
    max_ta_per_user: int = 80,
) -> dict[str, Any]:
    results: dict[str, Any] = {}

    print("Loading SEALED held-out odd-hash human users...")
    bio_eval = load_real_human_strokes("bioident", eval_only=True, max_strokes_per_user=max_bio_per_user, seed=seed)
    ta_eval = load_real_human_strokes("touchalytics", eval_only=True, max_strokes_per_user=max_ta_per_user, seed=seed)
    comb_eval = bio_eval + ta_eval

    n_bio_u = len({s.user_id for s in bio_eval})
    n_ta_u = len({s.user_id for s in ta_eval})
    print(f"  BioIdent held-out:     {len(bio_eval)} strokes from {n_bio_u} odd-hash users")
    print(f"  Touchalytics held-out: {len(ta_eval)} strokes from {n_ta_u} odd-hash users")
    print(f"  Combined held-out:     {len(comb_eval)} strokes from {n_bio_u + n_ta_u} odd-hash users")

    # 1. Human-vs-Human sanity checks
    print("\n=== SANITY CHECK 1: Human vs Human (Sealed Odd-Hash Split by user_id) ===")
    results["sanity_hvh_bioident_meta"] = human_vs_human_sanity(bio_eval, with_metadata=True, seed=777, label="HvH_BioIdent_Meta")
    results["sanity_hvh_touchalytics_meta"] = human_vs_human_sanity(ta_eval, with_metadata=True, seed=777, label="HvH_Touchalytics_Meta")
    results["sanity_hvh_combined_meta"] = human_vs_human_sanity(comb_eval, with_metadata=True, seed=777, label="HvH_Combined_Meta")
    for k in ("sanity_hvh_bioident_meta", "sanity_hvh_touchalytics_meta", "sanity_hvh_combined_meta"):
        r = results[k]
        print(f"  {r['label']:26s} | stroke={r['stroke_aucs']} | max_stroke={r['max_stroke_auc']} | max_sess={r['max_session_auc']} | max_user={r['max_user_auc']}")

    # 2. Legacy baseline check
    print("\n=== SANITY CHECK 2: Legacy robotapp/human.py Bezier Baseline vs Real Humans ===")
    legacy = simulate_legacy_robotapp_strokes(n_users=n_bio_u, strokes_per_user=max_bio_per_user, seed=42)
    results["baseline_legacy_meta"] = evaluate_suite(bio_eval, legacy, with_metadata=True, label="Legacy_BioIdent_Meta")
    results["baseline_legacy_kin"] = evaluate_suite(bio_eval, legacy, with_metadata=False, label="Legacy_BioIdent_KinOnly")
    for k in ("baseline_legacy_meta", "baseline_legacy_kin"):
        r = results[k]
        print(f"  {r['label']:26s} | max_stroke={r['max_stroke_auc']} | max_sess={r['max_session_auc']} | max_user={r['max_user_auc']} | stroke={r['stroke_aucs']}")

    if sanity_only:
        return results

    # 3. Synthesize & Evaluate TouchSynthesizer (strictly 1-to-1 disjoint personas, zero archetype duplication!)
    from robotapp.touch_model import DEFAULT_TEMPLATE_PATH, TouchSynthesizer

    synth = TouchSynthesizer(seed=seed)
    n_even_bio_u = len(synth._bank["datasets"]["bioident"]["users"])
    n_even_ta_u = len(synth._bank["datasets"]["touchalytics"]["users"])
    n_syn_bio_u = min(n_bio_u, n_even_bio_u)
    n_syn_ta_u = min(n_ta_u, n_even_ta_u)
    bio_spu = max(1, round(len(bio_eval) / max(1, n_syn_bio_u)))
    ta_spu = max(1, round(len(ta_eval) / max(1, n_syn_ta_u)))

    print("\n=== GENERATING SYNTHETIC EVAL STROKES (Strictly Even-Hash Templates Only) ===")
    bio_syn_raw = synth.synthesize_for_eval("bioident", n_users=n_syn_bio_u, strokes_per_user=bio_spu, seed=seed + 101)
    ta_syn_raw = synth.synthesize_for_eval("touchalytics", n_users=n_syn_ta_u, strokes_per_user=ta_spu, seed=seed + 202)
    bio_syn = _convert_synth_strokes(bio_syn_raw, "bioident")
    ta_syn = _convert_synth_strokes(ta_syn_raw, "touchalytics")
    comb_syn = bio_syn + ta_syn
    print(f"  Synthetic BioIdent: {len(bio_syn)} strokes ({n_syn_bio_u} disjoint personas)")
    print(f"  Synthetic Touchalytics: {len(ta_syn)} strokes ({n_syn_ta_u} disjoint personas)")

    # 4. Non-Replay / Diversity Proof
    print("\n=== SANITY CHECK 3: Non-Replay / Diversity Proof (32-pt normalized x,y,t,p,s) ===")
    results["diversity_bioident"] = compute_non_replay_diversity(bio_syn, DEFAULT_TEMPLATE_PATH, dataset="bioident")
    results["diversity_touchalytics"] = compute_non_replay_diversity(ta_syn, DEFAULT_TEMPLATE_PATH, dataset="touchalytics")
    for k in ("diversity_bioident", "diversity_touchalytics"):
        d = results[k]
        print(
            f"  {k:24s} | L2 min={d['l2_min']:.4f} med={d['l2_median']:.4f} | "
            f"RMS min={d['rms_min']:.4f} med={d['rms_median']:.4f} | "
            f"exact_dupes={d['exact_dupes_rms_lt_1e4']} | uniq_start={d['unique_start_ratio']} uniq_end={d['unique_end_ratio']}"
        )

    # 4b. Theoretical Human-vs-Human Bayes Floor (REAL EVEN vs REAL ODD) for unstratified BioIdent & Touchalytics
    print("\n=== BAYES FLOOR CHECK: REAL EVEN-HASH HUMANS vs REAL ODD-HASH HUMANS ===")
    bio_even_real = [
        EvalStroke(s.user_id, s.session_id, s.samples, "bot", s.dataset, s.direction, s.width, s.height)
        for s in load_real_human_strokes("bioident", eval_only=False, max_strokes_per_user=max_bio_per_user, seed=seed)
    ]
    ta_even_real = [
        EvalStroke(s.user_id, s.session_id, s.samples, "bot", s.dataset, s.direction, s.width, s.height)
        for s in load_real_human_strokes("touchalytics", eval_only=False, max_strokes_per_user=max_ta_per_user, seed=seed)
    ]
    results["bayes_floor_bioident_meta"] = evaluate_suite(bio_eval, bio_even_real, with_metadata=True, label="BayesFloor_Bio_Meta", seed=seed)
    results["bayes_floor_bioident_kin"] = evaluate_suite(bio_eval, bio_even_real, with_metadata=False, label="BayesFloor_Bio_Kin", seed=seed)
    results["bayes_floor_touchalytics_meta"] = evaluate_suite(ta_eval, ta_even_real, with_metadata=True, label="BayesFloor_TA_Meta", seed=seed)
    for k in ("bayes_floor_bioident_meta", "bayes_floor_bioident_kin", "bayes_floor_touchalytics_meta"):
        r = results[k]
        print(f"  {r['label']:22s} | max_stroke={r['max_stroke_auc']:.4f} | max_sess={r['max_session_auc']:.4f} | max_user={r['max_user_auc']:.4f} | {r['stroke_aucs']}")

    # 5. Adversarial Evaluation across Sealed Odd-Hash BioIdent, Touchalytics, Combined
    print("\n=== PART A: SEALED ODD-HASH ADVERSARIAL EVALUATION (6 Adversaries, 5-fold user_id StratifiedGroupKFold) ===")
    eval_jobs = [
        ("bioident_meta", bio_eval, bio_syn, True),
        ("bioident_kin", bio_eval, bio_syn, False),
        ("touchalytics_meta", ta_eval, ta_syn, True),
        ("touchalytics_kin", ta_eval, ta_syn, False),
        ("combined_meta", comb_eval, comb_syn, True),
        ("combined_kin", comb_eval, comb_syn, False),
    ]
    for key, h_st, b_st, meta_flag in eval_jobs:
        res = evaluate_suite(h_st, b_st, with_metadata=meta_flag, label=key, seed=seed)
        results[key] = res
        print(
            f"  {key:20s} | max_stroke={res['max_stroke_auc']:.4f} | max_sess={res['max_session_auc']:.4f} | "
            f"max_user={res['max_user_auc']:.4f} | {res['stroke_aucs']}"
        )
        print(f"    user_aucs={res['user_aucs']}")
        print(f"    top_lgb={res['top_lgb_features'][:8]}")

    # 6. Part B: Strictly User-Disjoint, Device-Stratified 50/50 BioIdent Evaluation (Unbiased Hardware Balance)
    print("\n=== PART B: USER-DISJOINT DEVICE-STRATIFIED BIOIDENT 50/50 SPLIT (ZERO USER OVERLAP) ===")
    strat = _evaluate_bioident_device_stratified(max_bio_per_user=max_bio_per_user, seed=seed)
    results["bioident_device_stratified"] = strat
    print(f"  Split: {strat['n_train_users']} train users vs {strat['n_eval_users']} eval users | diversity={strat['diversity']}")
    for subk in ("real_train_vs_eval_meta", "real_train_vs_eval_kin", "syn_vs_eval_meta", "syn_vs_eval_kin"):
        r = strat[subk]
        print(
            f"  {r['label']:24s} | max_stroke={r['max_stroke_auc']:.4f} | max_sess={r['max_session_auc']:.4f} | "
            f"max_user={r['max_user_auc']:.4f} | {r['stroke_aucs']}"
        )

    return results


def main() -> None:
    parser = argparse.ArgumentParser(description="Un-gameable adversarial input-fidelity evaluator")
    parser.add_argument("--sanity-only", action="store_true", help="Run only Human-vs-Human and Legacy baseline checks")
    parser.add_argument("--live-jsonl", type=Path, default=None, help="Evaluate a live MotionProbe JSONL file")
    parser.add_argument("--human-jsonl", type=Path, default=None, help="Optional real Infinix human MotionProbe JSONL reference")
    parser.add_argument("--seed", type=int, default=2026)
    parser.add_argument("--json-out", type=Path, default=None, help="Optional path to save JSON results")
    args = parser.parse_args()

    if args.live_jsonl is not None:
        out = evaluate_live_jsonl(args.live_jsonl, human_jsonl_path=args.human_jsonl)
        print(json.dumps(out, indent=2))
        if args.json_out:
            args.json_out.write_text(json.dumps(out, indent=2), encoding="utf-8")
    else:
        out = run_full_benchmark(sanity_only=args.sanity_only, seed=args.seed)
        if args.json_out:
            args.json_out.write_text(json.dumps(out, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()

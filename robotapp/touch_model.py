"""Pure-stdlib stochastic human touch trajectory synthesizer.

Synthesizes novel, biomechanically realistic Android touch strokes (swipes,
vertical/horizontal feed swipes, taps, long presses, and user-consistent
evaluation sessions) strictly from the EVEN-hash training template bank
(`robotapp/data/touch_templates.json.gz`), with ZERO third-party runtime
dependencies (`numpy`/`scikit-learn`/`lightgbm` are never imported).

Physics modeled (v2 — micro-physics-preserving modular synthesis):
- Exact macro-geometry transfer from a length-matched partner template `B`
  (preserving exact screen edge hits, displacement-duration joint coupling,
  and native digitizer lattice) plus tiny variance-neutral interior jitter.
- Smooth low-order covariance-preserving spherical arc morphing between `A`
  and `B` (exact mean/variance of thumb curvature with zero high-frequency
  zig-zag distortion of jerk, turning angles, or tremor spectrum).
- Exact hardware VSYNC / driver timing backbone with fresh terminal `dt_last`
  and realistic `ACTION_UP` contact duplication.
- Lossless piecewise-constant viscoelastic `(pressure, size)` recombination
  from an independent same-device donor `C` via zero-order hold mapping
  (preserving exact step quantization, flat plateaus, `pa_corr`, and `pv_corr`).
"""

from __future__ import annotations

import bisect
import gzip
import json
import math
import random
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

DEFAULT_TEMPLATE_PATH = Path(__file__).resolve().parent / "data" / "touch_templates.json.gz"
DEFAULT_INFINIX_TEMPLATE_PATH = Path(__file__).resolve().parent / "data" / "infinix_templates.json.gz"

# Real Infinix X6815D (`mtk-tpd`) hardware constants
INFINIX_WIDTH = 1080
INFINIX_HEIGHT = 2460
INFINIX_PRESSURE_STEP = 0.001
INFINIX_SIZE_STEP = 0.010

_TEMPLATE_CACHE: dict[str, dict[str, Any]] = {}
_DATASET_INDEX_CACHE: dict[int, dict[str, dict[str, Any]]] = {}
_INFINIX_CACHE: dict[str, dict[str, Any]] = {}


def _load_infinix_bank(path: Path | None = None) -> dict[str, Any] | None:
    p = Path(path) if path is not None else DEFAULT_INFINIX_TEMPLATE_PATH
    if not p.exists():
        return None
    key = str(p.resolve())
    cached = _INFINIX_CACHE.get(key)
    if cached is not None:
        return cached
    with gzip.open(p, "rt", encoding="utf-8") as f:
        data = json.load(f)
    _INFINIX_CACHE[key] = data
    return data


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def _quantize_step(value: float, step: float, lo: float, hi: float) -> float:
    return _clamp(round(value / step) * step, lo, hi)


def _classify_direction(dx: float, dy: float) -> str:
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


def _dt_bin(dt: int) -> int:
    if dt <= 0:
        return 0
    if dt <= 40:
        return dt
    if dt <= 80:
        return ((dt + 2) // 5) * 5
    return min(200, ((dt + 5) // 10) * 10)


def _weighted_choice(rng: random.Random, pairs: list[list[int]], default: int = 17) -> int:
    if not pairs:
        return default
    total = 0
    for _, w in pairs:
        total += w
    if total <= 0:
        return pairs[0][0]
    r = rng.uniform(0.0, float(total))
    acc = 0.0
    for val, w in pairs:
        acc += w
        if r <= acc:
            return int(val)
    return int(pairs[-1][0])


def _interp_1d(u_src: list[float], v_src: list[float], u_dst: list[float]) -> list[float]:
    n_s = len(u_src)
    if n_s == 0:
        return [0.0 for _ in u_dst]
    if n_s == 1:
        return [v_src[0] for _ in u_dst]
    out: list[float] = []
    j = 0
    for u in u_dst:
        while j + 1 < n_s - 1 and u_src[j + 1] < u:
            j += 1
        u0 = u_src[j]
        u1 = u_src[j + 1]
        if u1 <= u0 + 1e-9:
            out.append(v_src[j])
        else:
            frac = _clamp((u - u0) / (u1 - u0), 0.0, 1.0)
            out.append(v_src[j] + frac * (v_src[j + 1] - v_src[j]))
    return out


def _rank_resample_pair(
    v1_src: list[float],
    v2_src: list[float],
    m_dst: int,
) -> tuple[list[float], list[float]]:
    """Monotone rank-index transfer: exact 1-to-1 bijection when len(src) == m_dst,
    preserving step plateaus, quantization, and dp_nonzero_frac with zero collisions."""
    n_s = len(v1_src)
    if n_s == 0:
        z = [0.0 for _ in range(m_dst)]
        return z, list(z)
    if n_s == m_dst:
        return list(v1_src), list(v2_src)
    if m_dst <= 1:
        return [v1_src[0]], [v2_src[0]]
    out1: list[float] = []
    out2: list[float] = []
    denom = float(m_dst - 1)
    scale = float(n_s - 1)
    for i in range(m_dst):
        j = int(round((i / denom) * scale))
        out1.append(v1_src[j])
        out2.append(v2_src[j])
    return out1, out2


def _angle_diff(a: float, b: float) -> float:
    d = (a - b + math.pi) % (2.0 * math.pi) - math.pi
    return abs(d)


def _load_template_bank(path: Path | None = None) -> dict[str, Any]:
    target = Path(path) if path is not None else DEFAULT_TEMPLATE_PATH
    key = str(target.resolve())
    cached = _TEMPLATE_CACHE.get(key)
    if cached is not None:
        return cached
    with gzip.open(target, "rt", encoding="utf-8") as f:
        data = json.load(f)
    _TEMPLATE_CACHE[key] = data
    return data


@dataclass(frozen=True)
class TouchSample:
    """One timestamped Android MotionEvent touch contact sample."""

    t_ms: float
    x: float
    y: float
    pressure: float
    size: float
    touch_major: float
    touch_minor: float


@dataclass(frozen=True)
class TouchStroke:
    """A complete single-finger Android touch gesture from ACTION_DOWN to ACTION_UP."""

    samples: list[TouchSample]
    kind: str
    direction: str

    @property
    def duration_ms(self) -> float:
        if len(self.samples) < 2:
            return 0.0
        return float(self.samples[-1].t_ms - self.samples[0].t_ms)

    def actions(self) -> list[int]:
        """Return Android MotionEvent actions (0=DOWN, 2=MOVE, 1=UP)."""
        n = len(self.samples)
        if n == 0:
            return []
        if n == 1:
            return [0]
        return [0] + [2] * (n - 2) + [1]

    def to_motion_events(
        self,
        *,
        device_id: int = 3,
        tool_type: int = 1,
        flags: int = 0,
        down_time_ms: int = 0,
    ) -> list[dict[str, Any]]:
        """Serialize stroke to MotionProbe-compatible MotionEvent dicts."""
        acts = self.actions()
        events: list[dict[str, Any]] = []
        for idx, (sample, act) in enumerate(zip(self.samples, acts)):
            dt = sample.t_ms - self.samples[idx - 1].t_ms if idx > 0 else 0.0
            hist = 0 if act != 2 or dt <= 11.0 else min(6, max(0, int(round(dt / 8.33)) - 1))
            events.append({
                "eventTime": int(round(down_time_ms + sample.t_ms)),
                "downTime": int(down_time_ms),
                "t_ms": round(sample.t_ms, 2),
                "action": act,
                "x": round(sample.x, 3),
                "y": round(sample.y, 3),
                "pressure": round(sample.pressure, 4),
                "size": round(sample.size, 4),
                "touchMajor": round(sample.touch_major, 2),
                "touchMinor": round(sample.touch_minor, 2),
                "deviceId": device_id,
                "toolType": tool_type,
                "flags": flags,
                "isVirtual": False,
                "historySize": hist,
            })
        return events

    @staticmethod
    def from_live_motion_probe(
        source: str | Path | Iterable[dict[str, Any]],
        *,
        return_metadata: bool = False,
    ) -> list[Any]:
        return from_live_motion_probe(source, return_metadata=return_metadata)


def _parse_action(raw: Any) -> int:
    if isinstance(raw, int):
        return raw & 0xFF
    if isinstance(raw, float):
        return int(raw) & 0xFF
    s = str(raw).upper()
    if "DOWN" in s:
        return 0
    if "UP" in s:
        return 1
    if "CANCEL" in s:
        return 3
    if "MOVE" in s:
        return 2
    try:
        return int(s) & 0xFF
    except ValueError:
        return 2


def _extract_event_fields(rec: dict[str, Any]) -> dict[str, Any]:
    t_val = rec.get("eventTime", rec.get("event_time", rec.get("t_ms", rec.get("t", rec.get("timestamp", 0.0)))))
    x_val = rec.get("x", rec.get("rawX", rec.get("raw_x", 0.0)))
    y_val = rec.get("y", rec.get("rawY", rec.get("raw_y", 0.0)))
    p_val = rec.get("pressure", 0.5)
    s_val = rec.get("size", 0.1)
    tmaj = rec.get("touchMajor", rec.get("touch_major", float(s_val) * 100.0))
    tmin = rec.get("touchMinor", rec.get("touch_minor", float(tmaj) * 0.88))
    dev_id = rec.get("deviceId", rec.get("device_id", -1))
    input_dev = rec.get("inputDevice")
    if isinstance(input_dev, dict) and "isVirtual" in input_dev:
        is_virt = input_dev["isVirtual"]
    else:
        is_virt = rec.get("isVirtual", rec.get("is_virtual", int(dev_id) <= 0))
    dev_name = input_dev.get("name") if isinstance(input_dev, dict) else rec.get("deviceName")
    flags = rec.get("flags", 0)
    hist_raw = rec.get("history") if rec.get("history") is not None else rec.get("historical")
    hist_default = len(hist_raw) if isinstance(hist_raw, list) else 0
    hist_sz = rec.get("historySize", rec.get("history_size", hist_default))
    return {
        "t_ms": float(t_val),
        "action": _parse_action(rec.get("action", rec.get("actionName", 2))),
        "x": float(x_val),
        "y": float(y_val),
        "pressure": float(p_val),
        "size": float(s_val),
        "touch_major": float(tmaj),
        "touch_minor": float(tmin),
        "device_id": int(dev_id),
        "device_name": str(dev_name) if dev_name is not None else None,
        "is_virtual": bool(is_virt),
        "flags": int(flags),
        "history_size": int(hist_sz),
        "width": float(rec.get("width", rec.get("screenW", INFINIX_WIDTH))),
        "height": float(rec.get("height", rec.get("screenH", INFINIX_HEIGHT))),
        "user_id": rec.get("user_id", rec.get("userId")),
        "session_id": rec.get("session_id", rec.get("sessionId")),
        "history": rec.get("history", rec.get("historical")),
    }


def from_live_motion_probe(
    source: str | Path | Iterable[dict[str, Any]],
    *,
    return_metadata: bool = False,
    history_mode: str = "raw_kernel",
) -> list[Any]:
    """Parse Infinix X6815D MotionProbe JSONL (event-per-line or stroke-per-line) into TouchStrokes.

    `history_mode`:
      - `"raw_kernel"` (default): on batched `ACTION_MOVE` events (`historySize > 0`), emit the
        un-resampled kernel samples from `history[]` instead of appending Android 13's VSYNC
        extrapolated tail twice; keeps `history_max` from the parent `historySize`.
      - `"top_only"`: emit only the top-level `MotionEvent` per callback.
      - `"expand_all"`: emit both `history[]` entries and the top-level event.
    """
    records: list[dict[str, Any]] = []
    if isinstance(source, (str, Path)):
        path = Path(source)
        with path.open(encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                records.append(json.loads(line))
    else:
        records = list(source)

    results: list[Any] = []
    cur_events: list[dict[str, Any]] = []

    def _emit_stroke(evts: list[dict[str, Any]], override_meta: dict[str, Any] | None = None) -> None:
        if len(evts) < 2:
            return
        t0 = evts[0]["t_ms"]
        samples: list[TouchSample] = []
        for ev in evts:
            samples.append(
                TouchSample(
                    t_ms=float(ev["t_ms"] - t0),
                    x=float(ev["x"]),
                    y=float(ev["y"]),
                    pressure=float(ev["pressure"]),
                    size=float(ev["size"]),
                    touch_major=float(ev["touch_major"]),
                    touch_minor=float(ev["touch_minor"]),
                )
            )
        dx = samples[-1].x - samples[0].x
        dy = samples[-1].y - samples[0].y
        disp = math.hypot(dx, dy)
        direction = _classify_direction(dx, dy) if disp >= 25.0 else "tap"
        kind = "tap" if direction == "tap" else "swipe"
        if override_meta and override_meta.get("kind"):
            kind = str(override_meta["kind"])
        stroke = TouchStroke(samples=samples, kind=kind, direction=direction)
        if not return_metadata:
            results.append(stroke)
            return
        meta = {
            "device_id": evts[0]["device_id"],
            "device_name": evts[0].get("device_name"),
            "is_virtual": any(e["is_virtual"] for e in evts),
            "flags_max": max(e["flags"] for e in evts),
            "history_max": max(e["history_size"] for e in evts),
            "width": evts[0]["width"],
            "height": evts[0]["height"],
        }
        if evts[0].get("user_id") is not None:
            meta["user_id"] = evts[0]["user_id"]
        if evts[0].get("session_id") is not None:
            meta["session_id"] = evts[0]["session_id"]
        if override_meta:
            for k in ("user_id", "session_id", "width", "height", "device_id", "is_virtual", "flags_max", "history_max"):
                if k in override_meta and override_meta[k] is not None:
                    meta[k] = override_meta[k]
        results.append((stroke, meta))

    for rec in records:
        # Skip non-touch records from MotionProbe.apk (e.g. type="snapshot" or non-touch channels)
        rec_type = rec.get("type")
        if rec_type is not None and str(rec_type).lower() != "motion":
            continue
        rec_chan = rec.get("channel")
        if rec_chan is not None and str(rec_chan).lower() != "touch":
            continue
        if rec.get("hudTouch"):
            continue

        if isinstance(rec.get("samples"), list) or isinstance(rec.get("events"), list):
            raw_list = rec.get("samples") or rec.get("events") or []
            evts = [_extract_event_fields(item) for item in raw_list]
            override = {
                "kind": rec.get("kind"),
                "user_id": rec.get("user_id", rec.get("userId")),
                "session_id": rec.get("session_id", rec.get("sessionId")),
                "width": rec.get("width", rec.get("screenW")),
                "height": rec.get("height", rec.get("screenH")),
                "device_id": rec.get("deviceId", rec.get("device_id")),
                "is_virtual": rec.get("isVirtual", rec.get("is_virtual")),
                "flags_max": rec.get("flags"),
                "history_max": rec.get("historySize", rec.get("history_size")),
            }
            _emit_stroke(evts, override_meta=override)
            continue

        ev = _extract_event_fields(rec)
        act = ev["action"]
        if act == 0:
            cur_events = [ev]
        elif cur_events:
            hist_list = ev.get("history") if isinstance(ev.get("history"), list) else []
            if history_mode == "raw_kernel" and act == 2 and hist_list:
                for h_item in hist_list:
                    if isinstance(h_item, dict):
                        hev = _extract_event_fields(
                            {**rec, **h_item, "action": 2, "history": [], "historySize": ev["history_size"]}
                        )
                        cur_events.append(hev)
                # Keep top-level `ev` unless it is an Android InputConsumer VSYNC-resampled extrapolation
                # (same pressure & size as last history item, <= 9 ms past it, linearly extrapolated along
                # prev -> last_h). Keeps genuine batched kernel samples that land in the same VSYNC window.
                last_h = cur_events[-1]
                dt_resamp = ev["t_ms"] - last_h["t_ms"]
                same_ps = (
                    abs(ev["pressure"] - last_h["pressure"]) < 1e-6
                    and abs(ev["size"] - last_h["size"]) < 1e-6
                )
                is_resampled = False
                if same_ps and 0.0 <= dt_resamp <= 9.5 and len(cur_events) >= 2:
                    prev_e = cur_events[-2]
                    dt_prev = last_h["t_ms"] - prev_e["t_ms"]
                    if dt_prev > 0.5:
                        alpha = (ev["t_ms"] - prev_e["t_ms"]) / dt_prev
                        pred_x = prev_e["x"] + alpha * (last_h["x"] - prev_e["x"])
                        pred_y = prev_e["y"] + alpha * (last_h["y"] - prev_e["y"])
                        # Allow up to 1.2 ms sub-millisecond timestamp truncation error in linear velocity
                        v_px_ms = math.hypot(last_h["x"] - prev_e["x"], last_h["y"] - prev_e["y"]) / dt_prev
                        tol = max(1.5, v_px_ms * 1.2)
                        if math.hypot(ev["x"] - pred_x, ev["y"] - pred_y) <= tol:
                            is_resampled = True
                if not is_resampled:
                    # Also tag as a possible AOSP VSYNC forward-interpolation candidate (between
                    # last_h and the next batch's first sample) when pressure & size match last_h.
                    if same_ps and 0.0 <= dt_resamp <= 16.5:
                        ev["_resamp_cand"] = True
                    cur_events.append(ev)
            elif history_mode == "expand_all" and hist_list:
                for h_item in hist_list:
                    if isinstance(h_item, dict):
                        hev = _extract_event_fields(
                            {**rec, **h_item, "action": 2, "history": [], "historySize": ev["history_size"]}
                        )
                        cur_events.append(hev)
                cur_events.append(ev)
            else:
                cur_events.append(ev)
            if act in (1, 3):
                if history_mode == "raw_kernel" and len(cur_events) >= 3:
                    cleaned = [cur_events[0]]
                    for idx_e in range(1, len(cur_events) - 1):
                        ce = cur_events[idx_e]
                        if ce.get("_resamp_cand"):
                            pe = cleaned[-1]
                            ne = cur_events[idx_e + 1]
                            dt_span = ne["t_ms"] - pe["t_ms"]
                            if dt_span > 0.5 and pe["t_ms"] <= ce["t_ms"] <= ne["t_ms"]:
                                alpha = (ce["t_ms"] - pe["t_ms"]) / dt_span
                                px = pe["x"] + alpha * (ne["x"] - pe["x"])
                                py = pe["y"] + alpha * (ne["y"] - pe["y"])
                                v_px_ms = math.hypot(ne["x"] - pe["x"], ne["y"] - pe["y"]) / dt_span
                                if math.hypot(ce["x"] - px, ce["y"] - py) <= max(2.0, v_px_ms * 1.5):
                                    continue
                        cleaned.append(ce)
                    cleaned.append(cur_events[-1])
                    cur_events = cleaned
                _emit_stroke(cur_events)
                cur_events = []

    return results


def _unpack_template(
    tmpl: dict[str, Any],
    dev_prof: dict[str, Any],
) -> tuple[list[float], list[float], list[float], list[float], list[float], int]:
    """Return cumulative `(ts, xps, yps, ps, as_, m_act)` in exact 1080x2460 pixel coords & lossless sensor floats."""
    dts = tmpl["dt"]
    ts: list[float] = []
    acc = 0.0
    for d in dts:
        acc += float(d)
        ts.append(acc)
    if "xp" in tmpl:
        xps = [float(v) for v in tmpl["xp"]]
        yps = [float(v) for v in tmpl["yp"]]
    else:
        xps = [float(v) * INFINIX_WIDTH for v in tmpl["x"]]
        yps = [float(v) * INFINIX_HEIGHT for v in tmpl["y"]]
    p_lvls = dev_prof["p_levels"]
    a_lvls = dev_prof["a_levels"]
    ps = [float(p_lvls[i]) for i in tmpl["pi"]]
    as_ = [float(a_lvls[i]) for i in tmpl["ai"]]
    m_act = int(tmpl["m"])
    return ts, xps, yps, ps, as_, m_act


def _active_chord_projection(
    ts: list[float],
    xps: list[float],
    yps: list[float],
    m_act: int,
) -> tuple[list[float], list[float], list[float]]:
    """Return isotropic pixel-space `(u, s, d_perp)` on active frames `0 .. m_act - 1`."""
    t0 = ts[0]
    t_span = max(1.0, ts[m_act - 1] - t0)
    x0, y0 = xps[0], yps[0]
    x1, y1 = xps[m_act - 1], yps[m_act - 1]
    dx, dy = x1 - x0, y1 - y0
    chord = max(1e-6, math.hypot(dx, dy))
    ux, uy = dx / chord, dy / chord
    us: list[float] = []
    ss: list[float] = []
    ds: list[float] = []
    for i in range(m_act):
        us.append(_clamp((ts[i] - t0) / t_span, 0.0, 1.0))
        rx = xps[i] - x0
        ry = yps[i] - y0
        ss.append((rx * ux + ry * uy) / chord)
        ds.append((-rx * uy + ry * ux) / chord)
    return us, ss, ds


class TouchSynthesizer:
    """Stochastic non-replay human touchscreen synthesizer."""

    def __init__(
        self,
        seed: int | None = None,
        profile_id: str | None = None,
        template_path: Path | None = None,
        template_bank: dict[str, Any] | None = None,
        hardware_profile: str = "generic",
        infinix_template_path: Path | None = None,
    ) -> None:
        self.seed = seed
        self.profile_id = profile_id
        self.hardware_profile = hardware_profile
        if seed is not None:
            self.rng = random.Random(seed)
        elif profile_id is not None:
            self.rng = random.Random(f"profile:{profile_id}")
        else:
            self.rng = random.Random()
        self._bank = template_bank if template_bank is not None else _load_template_bank(template_path)
        self._infinix_bank = _load_infinix_bank(infinix_template_path)
        if template_bank is None:
            bank_key = id(self._bank)
            cached_indices = _DATASET_INDEX_CACHE.get(bank_key)
            if cached_indices is None:
                cached_indices = {ds_name: self._build_dataset_index(ds_name) for ds_name in self._bank["datasets"]}
                _DATASET_INDEX_CACHE[bank_key] = cached_indices
            self._indices = cached_indices
        else:
            self._indices = {ds_name: self._build_dataset_index(ds_name) for ds_name in self._bank["datasets"]}

        p_rng = random.Random(f"persona:{profile_id}:{seed}") if (profile_id or seed is not None) else self.rng
        self._prod_speed_scale = _clamp(p_rng.gauss(1.0, 0.09), 0.78, 1.28)
        self._prod_pressure_base = _clamp(p_rng.gauss(0.42, 0.09), 0.24, 0.65)
        self._prod_size_base = _clamp(p_rng.gauss(0.15, 0.04), 0.08, 0.26)
        self._prod_thumb_x = _clamp(p_rng.gauss(0.56, 0.08), 0.35, 0.76)

    def _build_dataset_index(self, dataset: str) -> dict[str, Any]:
        ds = self._bank["datasets"][dataset]
        templates = ds["templates"]
        by_bucket: dict[str, list[int]] = {}
        by_dev_doc_dir: dict[str, list[int]] = {}
        by_dev_doc: dict[str, list[int]] = {}
        by_dev_dir: dict[str, list[int]] = {}
        by_dev: dict[int, list[int]] = {}
        by_dir: dict[str, list[int]] = {}
        users_by_dev: dict[int, list[int]] = {}

        for idx, tmpl in enumerate(templates):
            bkey = f"{tmpl['d']}_{tmpl['o']}_{tmpl['dir']}"
            by_bucket.setdefault(bkey, []).append(idx)
            by_dev_doc_dir.setdefault(f"{tmpl['d']}_{tmpl['c']}_{tmpl['dir']}", []).append(idx)
            by_dev_doc.setdefault(f"{tmpl['d']}_{tmpl['c']}", []).append(idx)
            ddkey = f"{tmpl['d']}_{tmpl['dir']}"
            by_dev_dir.setdefault(ddkey, []).append(idx)
            by_dev.setdefault(int(tmpl["d"]), []).append(idx)
            by_dir.setdefault(str(tmpl["dir"]), []).append(idx)

        for u_idx, u_obj in enumerate(ds["users"]):
            for dev in u_obj["dev_ids"]:
                users_by_dev.setdefault(int(dev), []).append(u_idx)

        return {
            "by_bucket": by_bucket,
            "by_dev_doc_dir": by_dev_doc_dir,
            "by_dev_doc": by_dev_doc,
            "by_dev_dir": by_dev_dir,
            "by_dev": by_dev,
            "by_dir": by_dir,
            "users_by_dev": users_by_dev,
        }

    @staticmethod
    def from_live_motion_probe(
        source: str | Path | Iterable[dict[str, Any]],
        *,
        return_metadata: bool = False,
    ) -> list[Any]:
        return from_live_motion_probe(source, return_metadata=return_metadata)

    def _sample_markov_times(
        self,
        rng: random.Random,
        dev_prof: dict[str, Any],
        target_active_ms: float,
        min_active_pts: int = 5,
    ) -> tuple[list[float], int]:
        """Generate integer-ms active timestamps + dt_last from device Markov model (for production swipes)."""
        if target_active_ms < 220.0:
            dt0_pool = dev_prof["dt0_short"] or dev_prof["dt0_med"]
        elif target_active_ms < 600.0:
            dt0_pool = dev_prof["dt0_med"] or dev_prof["dt0_short"]
        else:
            dt0_pool = dev_prof["dt0_long"] or dev_prof["dt0_med"]

        dt0 = int(rng.choice(dt0_pool))
        if dt0 >= target_active_ms - 18.0 and target_active_ms > 55.0:
            dt0 = max(12, int(round(target_active_ms * rng.uniform(0.18, 0.40))))

        ts: list[float] = [0.0, float(dt0)]
        markov = dev_prof["dt_mid_markov"]
        start_dist = dev_prof["dt_mid_start"]
        prev_dt = _weighted_choice(rng, start_dist, 17)
        cur_t = float(dt0)

        while len(ts) < 110:
            if len(ts) >= min_active_pts and cur_t >= target_active_ms:
                break
            nxt_t = cur_t + prev_dt
            if len(ts) >= min_active_pts and nxt_t > target_active_ms:
                if (nxt_t - target_active_ms) < (target_active_ms - cur_t):
                    ts.append(nxt_t)
                    cur_t = nxt_t
                break
            ts.append(nxt_t)
            cur_t = nxt_t
            trans = markov.get(str(_dt_bin(prev_dt)))
            prev_dt = _weighted_choice(rng, trans, prev_dt) if trans else _weighted_choice(rng, start_dist, 17)

        dt_last = int(rng.choice(dev_prof["dt_last"]))
        return ts, dt_last

    def _pick_macro_partner(
        self,
        rng: random.Random,
        templates: list[dict[str, Any]],
        base_idx: int,
        pool: list[int],
    ) -> int:
        """Pick partner B != A closely matched in displacement, duration, and chord angle."""
        cands = [i for i in pool if i != base_idx]
        if not cands:
            return base_idx
        sample = rng.sample(cands, min(96, len(cands))) if len(cands) > 96 else cands
        base = templates[base_idx]
        b_ldisp = math.log(max(80.0, float(base["disp"])))
        b_ldur = math.log(max(40.0, float(base["dur"])))
        b_ang = float(base.get("ang", 0.0))
        scored: list[tuple[float, int]] = []
        for idx in sample:
            t = templates[idx]
            ldisp = math.log(max(80.0, float(t["disp"])))
            ldur = math.log(max(40.0, float(t["dur"])))
            ang = float(t.get("ang", 0.0))
            cost = abs(ldisp - b_ldisp) * 2.4 + abs(ldur - b_ldur) * 1.0 + _angle_diff(ang, b_ang) * 2.2
            scored.append((cost, idx))
        scored.sort(key=lambda x: x[0])
        top_k = min(10, len(scored))
        return scored[rng.randrange(top_k)][1]

    def _pick_sensor_donor(
        self,
        rng: random.Random,
        templates: list[dict[str, Any]],
        exclude: set[int],
        base_idx: int,
        pool: list[int],
    ) -> int:
        """Pick independent donor C (same device) prioritizing exact m_c == m_a (or smallest m_c >= m_a)."""
        cands = [i for i in pool if i not in exclude]
        if not cands:
            cands = [i for i in pool if i != base_idx] or pool
        base = templates[base_idx]
        m_a = int(base["m"])
        b_tp = float(base.get("tp", 0.4))
        b_ldur = math.log(max(40.0, float(base["dur"])))

        # First look for exact active-frame-count matches (1-to-1 bijection -> zero duplicate frames!)
        exact = [i for i in cands if int(templates[i]["m"]) == m_a]
        if exact:
            sample = rng.sample(exact, min(48, len(exact))) if len(exact) > 48 else exact
            scored = [
                (abs(float(templates[i].get("tp", 0.4)) - b_tp) * 1.2 + abs(math.log(max(40.0, float(templates[i]["dur"]))) - b_ldur) * 0.6, i)
                for i in sample
            ]
            scored.sort(key=lambda x: x[0])
            return scored[rng.randrange(min(8, len(scored)))][1]

        # Otherwise prefer m_c >= m_a (strictly monotone rank sampling -> zero artificial collisions!)
        ge = [i for i in cands if int(templates[i]["m"]) >= m_a]
        use_pool = ge if ge else cands
        sample = rng.sample(use_pool, min(96, len(use_pool))) if len(use_pool) > 96 else use_pool
        scored = []
        for idx in sample:
            t = templates[idx]
            dm = abs(int(t["m"]) - m_a) / max(4.0, float(m_a))
            tp = float(t.get("tp", 0.4))
            cost = dm * 4.0 + abs(tp - b_tp) * 1.0
            scored.append((cost, idx))
        scored.sort(key=lambda x: x[0])
        return scored[rng.randrange(min(8, len(scored)))][1]

    def _reflect_rank(self, rank: int, length: int, rng: random.Random, max_step: int = 4) -> int:
        """Detailed-balance symmetric step on `[0, length-1]` (exact uniform stationary law, != rank)."""
        if length <= 1:
            return 0
        if length == 2:
            return 1 - rank
        step_cap = min(max_step, length - 1)
        delta = rng.randint(1, step_cap)
        if rng.random() < 0.5:
            delta = -delta
        nxt = rank + delta
        # Symmetric reflection at boundaries preserves exact detailed balance P(i->j) == P(j->i)
        if nxt < 0:
            nxt = -nxt
        elif nxt >= length:
            nxt = 2 * (length - 1) - nxt
        nxt = max(0, min(length - 1, nxt))
        if nxt == rank:
            nxt = rank + 1 if rank + 1 < length else rank - 1
        return nxt

    def _build_persona_rank_tables(
        self,
        templates: list[dict[str, Any]],
        pool: list[int],
    ) -> tuple[
        dict[tuple[int, int, str, str], list[int]],
        dict[tuple[int, int, str], list[int]],
        dict[tuple[int, str, str, int], list[int]],
        dict[tuple[int, str, int], list[int]],
    ]:
        """Build sorted rank tables strictly inside one persona for zero-hubness partner matching."""
        by_strict: dict[tuple[int, int, str, str], list[int]] = {}
        by_dod: dict[tuple[int, int, str], list[int]] = {}
        by_dddm: dict[tuple[int, str, str, int], list[int]] = {}
        by_ddoc_m: dict[tuple[int, str, int], list[int]] = {}

        def _dt0_ratio(t: dict[str, Any]) -> float:
            dts = t["dt"]
            if len(dts) < 3:
                return 1.0
            mids = sorted(dts[2:-1]) if len(dts) > 3 else [dts[1]]
            med = float(mids[len(mids) // 2]) if mids else 17.0
            return float(dts[1]) / max(1.0, med)

        for idx in pool:
            t = templates[idx]
            d, o, dr, c, m = int(t["d"]), int(t["o"]), str(t["dir"]), str(t["c"]), int(t["m"])
            by_strict.setdefault((d, o, dr, c), []).append(idx)
            by_dod.setdefault((d, o, dr), []).append(idx)
            by_dddm.setdefault((d, c, dr, m), []).append(idx)
            by_ddoc_m.setdefault((d, c, m), []).append(idx)

        for lst in by_strict.values():
            lst.sort(key=lambda i: (float(templates[i]["disp"]), float(templates[i]["ang"])))
        for lst in by_dod.values():
            lst.sort(key=lambda i: (float(templates[i]["disp"]), float(templates[i]["ang"])))
        for lst in by_dddm.values():
            lst.sort(key=lambda i: (round(float(templates[i].get("tp", 0.4)), 2), _dt0_ratio(templates[i])))
        for lst in by_ddoc_m.values():
            lst.sort(key=lambda i: (round(float(templates[i].get("tp", 0.4)), 2), _dt0_ratio(templates[i])))
        return by_strict, by_dod, by_dddm, by_ddoc_m

    def _synthesize_dataset_stroke(
        self,
        rng: random.Random,
        dataset: str,
        base_idx: int,
        persona_pool: list[int] | None = None,
        *,
        persona_tables: tuple[Any, ...] | None = None,
        mirror_x: bool = False,
        width: float = INFINIX_WIDTH,
        height: float = INFINIX_HEIGHT,
    ) -> TouchStroke:
        """v8 Config-C synthesis: exact-m bijective sensor transfer + zero-hubness macro partner +
        subpixel-preserving integer-px interior jitter + proportional curvature scaling."""
        ds = self._bank["datasets"][dataset]
        idx_map = self._indices[dataset]
        templates = ds["templates"]
        base = templates[base_idx]
        dev = int(base["d"])
        ori = int(base["o"])
        doc_c = str(base["c"])
        direction = str(base["dir"])
        bkey = f"{dev}_{ori}_{direction}"
        dev_prof = ds["devices"][str(dev)]

        # 1. Zero-hubness detailed-balance macro partner B != A strictly inside persona.
        # On integer-grid devices (e.g. Touchalytics 320x533 dp), enforce symmetric chord-ratio &
        # angle compatibility so rotation + re-rounding never creates ±1 dp staircase artifacts.
        is_int_grid = dev_prof["subpix_x"] < 0.20
        max_log_disp = 0.14
        max_ang_diff = 0.14
        disp_a = max(1e-6, float(base["disp"]))
        ang_a = float(base["ang"])

        def _compatible_int_partner(cand_idx: int) -> bool:
            if cand_idx == base_idx:
                return False
            ct = templates[cand_idx]
            disp_c = max(1e-6, float(ct["disp"]))
            if abs(math.log(disp_c / disp_a)) > max_log_disp:
                return False
            da = abs(math.atan2(math.sin(float(ct["ang"]) - ang_a), math.cos(float(ct["ang"]) - ang_a)))
            return da <= max_ang_diff

        partner_idx = base_idx
        if persona_tables is not None:
            by_strict, by_dod, by_dddm, by_ddoc_m = persona_tables
            lst = by_strict.get((dev, ori, direction, doc_c))
            if lst is None or len(lst) < 2:
                lst = by_dod.get((dev, ori, direction))
            if lst is not None and len(lst) >= 2:
                pos = lst.index(base_idx)
                cand = lst[self._reflect_rank(pos, len(lst), rng, max_step=2 if is_int_grid else 3)]
                if not is_int_grid or _compatible_int_partner(cand):
                    partner_idx = cand
                else:
                    # Symmetric nearest-neighbor fallback within step 1 for integer-grid devices
                    cands_near = []
                    if pos > 0 and _compatible_int_partner(lst[pos - 1]):
                        cands_near.append(lst[pos - 1])
                    if pos + 1 < len(lst) and _compatible_int_partner(lst[pos + 1]):
                        cands_near.append(lst[pos + 1])
                    if cands_near:
                        partner_idx = rng.choice(cands_near)
        else:
            bucket_pool = idx_map["by_bucket"].get(bkey) or idx_map["by_dev_dir"].get(f"{dev}_{direction}") or idx_map["by_dev"][dev]
            cand = self._pick_macro_partner(rng, templates, base_idx, bucket_pool)
            if not is_int_grid or _compatible_int_partner(cand):
                partner_idx = cand
        partner = templates[partner_idx]

        # Unpack lossless base & partner templates
        ts_a, xps_a, yps_a, ps_a, as_a, m_a = _unpack_template(base, dev_prof)
        _, xps_b, yps_b, _, _, m_b = _unpack_template(partner, ds["devices"][str(partner["d"])])
        u_a, s_a, d_a = _active_chord_projection(ts_a, xps_a, yps_a, m_a)

        # 2. Exact-m bijective sensor transfer (m_c == m_a) inside persona, or exact discrete
        # ±1 pressure-ladder shift fallback (zero dp_nonzero_frac / pv_corr / p_mean-p_q50 distortion!)
        p_syn: list[float]
        a_syn: list[float]
        up_p: float
        up_a: float
        sensor_swapped = False
        if persona_tables is not None:
            _, _, by_dddm, by_ddoc_m = persona_tables
            el = by_dddm.get((dev, doc_c, direction, m_a))
            if el is None or len(el) < 2:
                el = by_ddoc_m.get((dev, doc_c, m_a))
            if el is not None and len(el) >= 2:
                pos = el.index(base_idx)
                c_idx = el[self._reflect_rank(pos, len(el), rng, max_step=2)]
                if c_idx == partner_idx and len(el) >= 3:
                    c_idx = el[self._reflect_rank(pos, len(el), rng, max_step=3)]
                _, _, _, ps_c, as_c, _ = _unpack_template(templates[c_idx], dev_prof)
                p_syn, a_syn = list(ps_c[:m_a]), list(as_c[:m_a])
                up_p, up_a = ps_c[-1], as_c[-1]
                sensor_swapped = True

        if not sensor_swapped:
            p_lvls = dev_prof["p_levels"]
            a_lvls = dev_prof["a_levels"]
            shift_p = rng.choice((-1, 1)) if len(p_lvls) >= 3 else 0
            pi_sh = [max(0, min(len(p_lvls) - 1, pi + shift_p)) for pi in base["pi"]]
            p_syn = [float(p_lvls[i]) for i in pi_sh[:m_a]]
            up_p = float(p_lvls[pi_sh[-1]])
            if partner_idx == base_idx and len(a_lvls) >= 3:
                shift_a = rng.choice((-1, 1))
                ai_sh = [max(0, min(len(a_lvls) - 1, ai + shift_a)) for ai in base["ai"]]
                a_syn = [float(a_lvls[i]) for i in ai_sh[:m_a]]
                up_a = float(a_lvls[ai_sh[-1]])
            else:
                a_syn = list(as_a[:m_a])
                up_a = as_a[-1]

        w0, h0 = float(dev_prof["w"]), float(dev_prof["h"])
        if dev_prof["orient_mode"] == "bioident":
            w_eff, h_eff = (max(w0, h0), min(w0, h0)) if ori == 1 else (min(w0, h0), max(w0, h0))
        else:
            w_eff, h_eff = (h0, w0) if ori == 2 else (w0, h0)

        # Proportional smooth curvature scaling: preserves straight strokes & full perp tails!
        # On integer-grid devices with partner_idx == base_idx, keep pure grid-preserving translation
        # so re-rounding never injects ±1 dp staircase artifacts into spec_high or dang_mean.
        same_shape = (partner_idx == base_idx)
        arc_scale = 1.0 if (is_int_grid and same_shape) else _clamp(rng.gauss(1.0, 0.022 if is_int_grid else 0.030), 0.92, 1.08)
        d_syn = [d_a[i] * arc_scale if 0 < i < m_a - 1 else 0.0 for i in range(m_a)]

        # Exact macro endpoints from B in pixel coordinates (0.0 and width-1.0 bit-exact!)
        x0_b = xps_b[0] * (width / INFINIX_WIDTH)
        y0_b = yps_b[0] * (height / INFINIX_HEIGHT)
        x1_b = xps_b[m_b - 1] * (width / INFINIX_WIDTH)
        y1_b = yps_b[m_b - 1] * (height / INFINIX_HEIGHT)

        if mirror_x:
            x0_b = (width - 1.0) - x0_b
            x1_b = (width - 1.0) - x1_b
            d_syn = [-v for v in d_syn]

        # Subpixel-preserving integer-pixel (or integer-dp on int-grid) interior translation
        # (never changes subpix_x/y fractions and never disturbs screen-edge hits 0.0 or width-1.0!)
        if is_int_grid:
            dp_x = width / w_eff
            dp_y = height / h_eff
            if 30.0 < x0_b < width - 31.0 and 30.0 < x1_b < width - 31.0:
                min_dp = 3 if same_shape else 1
                jdp_x = int(round(_clamp(rng.gauss(0.0, 2.5 if same_shape else 1.5), -6.0, 6.0)))
                if abs(jdp_x) < min_dp:
                    jdp_x = rng.choice((-min_dp, min_dp))
                x0_b += jdp_x * dp_x
                x1_b += jdp_x * dp_x
            if 60.0 < y0_b < height - 61.0 and 60.0 < y1_b < height - 61.0:
                min_dp = 4 if same_shape else 1
                jdp_y = int(round(_clamp(rng.gauss(0.0, 3.5 if same_shape else 2.0), -10.0, 10.0)))
                if abs(jdp_y) < min_dp:
                    jdp_y = rng.choice((-min_dp, min_dp))
                y0_b += jdp_y * dp_y
                y1_b += jdp_y * dp_y
        else:
            if 30.0 < x0_b < width - 31.0 and 30.0 < x1_b < width - 31.0:
                min_jx = 8.0 if same_shape else 1.0
                jx = float(round(_clamp(rng.gauss(0.0, 10.0 if same_shape else 4.0), -24.0, 24.0)))
                if abs(jx) < min_jx:
                    jx = rng.choice((-min_jx, min_jx))
                x0_b += jx
                x1_b += jx
            if 60.0 < y0_b < height - 61.0 and 60.0 < y1_b < height - 61.0:
                min_jy = 16.0 if same_shape else 2.0
                jy = float(round(_clamp(rng.gauss(0.0, 18.0 if same_shape else 8.0), -44.0, 44.0)))
                if abs(jy) < min_jy:
                    jy = rng.choice((-min_jy, min_jy))
                y0_b += jy
                y1_b += jy

        if is_int_grid:
            x0_b = _clamp((round((x0_b / width) * w_eff) / w_eff) * width, 0.0, width - 1.0)
            y0_b = _clamp((round((y0_b / height) * h_eff) / h_eff) * height, 0.0, height - 1.0)
            x1_b = _clamp((round((x1_b / width) * w_eff) / w_eff) * width, 0.0, width - 1.0)
            y1_b = _clamp((round((y1_b / height) * h_eff) / h_eff) * height, 0.0, height - 1.0)

        dx_b = x1_b - x0_b
        dy_b = y1_b - y0_b
        chord_b = max(1e-6, math.hypot(dx_b, dy_b))
        ux_b, uy_b = dx_b / chord_b, dy_b / chord_b

        # Reconstruct active samples in isotropic pixel space with EXACT endpoints
        samples: list[TouchSample] = []
        if is_int_grid and same_shape:
            # Pure integer-dp translation of A: zero quantization/rotation staircase artifacts!
            tx_off = x0_b - xps_a[0] * (width / INFINIX_WIDTH)
            ty_off = y0_b - yps_a[0] * (height / INFINIX_HEIGHT)
            for i in range(m_a):
                x_px = _clamp(xps_a[i] * (width / INFINIX_WIDTH) + tx_off, 0.0, width - 1.0)
                y_px = _clamp(yps_a[i] * (height / INFINIX_HEIGHT) + ty_off, 0.0, height - 1.0)
                x_px = _clamp((round((x_px / width) * w_eff) / w_eff) * width, 0.0, width - 1.0)
                y_px = _clamp((round((y_px / height) * h_eff) / h_eff) * height, 0.0, height - 1.0)
                tmaj = round(min(1.0, a_syn[i]) * 100.0, 2)
                samples.append(
                    TouchSample(
                        t_ms=float(ts_a[i]),
                        x=x_px,
                        y=y_px,
                        pressure=p_syn[i],
                        size=a_syn[i],
                        touch_major=tmaj,
                        touch_minor=round(tmaj * 0.88, 2),
                    )
                )
        else:
            for i in range(m_a):
                if i == 0:
                    x_px, y_px = x0_b, y0_b
                elif i == m_a - 1:
                    x_px, y_px = x1_b, y1_b
                else:
                    x_px = _clamp(x0_b + s_a[i] * dx_b - d_syn[i] * chord_b * uy_b, 0.0, width - 1.0)
                    y_px = _clamp(y0_b + s_a[i] * dy_b + d_syn[i] * chord_b * ux_b, 0.0, height - 1.0)
                    if is_int_grid:
                        x_px = _clamp((round((x_px / width) * w_eff) / w_eff) * width, 0.0, width - 1.0)
                        y_px = _clamp((round((y_px / height) * h_eff) / h_eff) * height, 0.0, height - 1.0)
                tmaj = round(min(1.0, a_syn[i]) * 100.0, 2)
                samples.append(
                    TouchSample(
                        t_ms=float(ts_a[i]),
                        x=x_px,
                        y=y_px,
                        pressure=p_syn[i],
                        size=a_syn[i],
                        touch_major=tmaj,
                        touch_minor=round(tmaj * 0.88, 2),
                    )
                )

        # Preserve exact terminal ACTION_UP contact structure coupled to base & donor C
        if len(ts_a) > m_a:
            dt_last = int(ts_a[-1] - ts_a[-2])
            up_t = max(40.0, min(2498.0, ts_a[m_a - 1] + float(dt_last)))
            last = samples[-1]
            up_tmaj = round(min(1.0, up_a) * 100.0, 2)
            samples.append(
                TouchSample(
                    t_ms=float(up_t),
                    x=last.x,
                    y=last.y,
                    pressure=up_p,
                    size=up_a,
                    touch_major=up_tmaj,
                    touch_minor=round(up_tmaj * 0.88, 2),
                )
            )

        final_dir = _classify_direction(samples[-1].x - samples[0].x, samples[-1].y - samples[0].y)
        return TouchStroke(samples=samples, kind="eval_stroke", direction=final_dir)

    def _synthesize_infinix_stroke(
        self,
        rng: random.Random,
        base_idx: int,
        swipes: list[dict[str, Any]],
        by_dir_sorted: dict[str, list[int]],
        *,
        target_start: tuple[float, float] | None = None,
        target_end: tuple[float, float] | None = None,
        duration_s: float | None = None,
        kind: str = "eval_stroke",
        width: int = INFINIX_WIDTH,
        height: int = INFINIX_HEIGHT,
    ) -> TouchStroke:
        """Synthesize a novel 240 Hz Infinix X6815D (`mtk-tpd`) stroke from even-block templates.

        Matches real hardware `mtk-tpd` exactly: 240 Hz (~4 ms) timing, integer raw pixel grid,
        `pressure == 1.0`, dynamic `size` in `0.01..0.15` (`touchMajor == touchMinor == 1..15 px`),
        and `dt_last` release debounce (`13..34 ms`).
        """
        base = swipes[base_idx]
        direction = str(base["dir"])
        m_a = int(base["m"])

        # 1. On 240 Hz integer-pixel mtk-tpd, rigid integer-pixel translation preserves exact
        # micro-turning angles (dang_mean), velocity profiles, and straightness without ±1 px
        # rotation staircases; chord transfer is used only for targeted production swipes.
        partner_idx = base_idx
        partner = base

        # 2. Zero-hubness detailed-balance size donor C != A sorted by (m, tp)
        m_sorted = sorted(range(len(swipes)), key=lambda i: (int(swipes[i]["m"]), float(swipes[i].get("tp", 0.4))))
        if len(m_sorted) >= 2:
            pos_m = m_sorted.index(base_idx)
            c_idx = m_sorted[self._reflect_rank(pos_m, len(m_sorted), rng, max_step=3)]
            c_sz = swipes[c_idx]["sz"]
            m_c = int(swipes[c_idx]["m"])
            if m_c == m_a:
                sz_active = list(c_sz[:m_a])
            else:
                sz_active = [
                    int(c_sz[min(m_c - 1, int(round(i * (m_c - 1) / max(1, m_a - 1))))])
                    for i in range(m_a)
                ]
            up_sz = int(sz_active[-1])
        else:
            sz_active = list(base["sz"][:m_a])
            up_sz = int(base["sz"][-1])

        # 3. Unpack base timing & coordinates
        dts_a = base["dt"]
        ts_a: list[float] = []
        acc = 0.0
        for d in dts_a:
            acc += float(d)
            ts_a.append(acc)
        xps_a = [float(v) for v in base["x"]]
        yps_a = [float(v) for v in base["y"]]
        u_a, s_a, d_a = _active_chord_projection(ts_a, xps_a, yps_a, m_a)

        # Optional explicit duration override for targeted production swipes
        ts_active = list(ts_a[:m_a])
        dt_last = int(dts_a[-1]) if len(dts_a) > m_a else int(rng.randint(15, 32))
        if duration_s is not None and m_a >= 3:
            target_ms = _clamp(float(duration_s) * 1000.0, 80.0, 2400.0)
            active_target = max(50.0, target_ms - dt_last)
            scale_t = active_target / max(1.0, ts_active[-1])
            ts_active = [0.0] + [float(max(1, int(round(t * scale_t)))) for t in ts_active[1:]]
            for i in range(1, len(ts_active)):
                if ts_active[i] < ts_active[i - 1]:
                    ts_active[i] = ts_active[i - 1]

        same_shape = (partner_idx == base_idx) and target_start is None
        samples: list[TouchSample] = []

        if same_shape:
            # Pure integer-pixel rigid translation of A's 240 Hz curve (zero staircase artifacts,
            # zero endpoint-clamping truncation, preserves exact straightness/dang_mean/velocity!).
            min_x_a = min(xps_a[:m_a])
            max_x_a = max(xps_a[:m_a])
            min_y_a = min(yps_a[:m_a])
            max_y_a = max(yps_a[:m_a])
            lo_jx = max(-36.0, 20.0 - min_x_a)
            hi_jx = min(36.0, float(width - 21) - max_x_a)
            lo_jy = max(-56.0, 140.0 - min_y_a)
            hi_jy = min(56.0, float(height - 141) - max_y_a)
            jx = float(round(_clamp(rng.gauss(0.0, 16.0), lo_jx, hi_jx))) if lo_jx <= hi_jx else 0.0
            jy = float(round(_clamp(rng.gauss(0.0, 24.0), lo_jy, hi_jy))) if lo_jy <= hi_jy else 0.0
            if abs(jx) < 6.0 and lo_jx <= -6.0 and hi_jx >= 6.0:
                jx = rng.choice((-8.0, 8.0))
            if abs(jy) < 10.0 and lo_jy <= -10.0 and hi_jy >= 10.0:
                jy = rng.choice((-14.0, 14.0))
            for i in range(m_a):
                rx = int(round(_clamp(xps_a[i] + jx, 0.0, float(width - 1))))
                ry = int(round(_clamp(yps_a[i] + jy, 0.0, float(height - 1))))
                sz_i = int(sz_active[i])
                samples.append(
                    TouchSample(
                        t_ms=float(ts_active[i]),
                        x=float(rx),
                        y=float(ry),
                        pressure=1.0,
                        size=round(sz_i / 100.0, 4),
                        touch_major=float(sz_i),
                        touch_minor=float(sz_i),
                    )
                )
        else:
            arc_scale = _clamp(rng.gauss(1.0, 0.025), 0.92, 1.08)
            d_syn = [d_a[i] * arc_scale if 0 < i < m_a - 1 else 0.0 for i in range(m_a)]
            if target_start is not None and target_end is not None:
                x0_b = _clamp(float(round(target_start[0])), 0.0, float(width - 1))
                y0_b = _clamp(float(round(target_start[1])), 0.0, float(height - 1))
                x1_b = _clamp(float(round(target_end[0])), 0.0, float(width - 1))
                y1_b = _clamp(float(round(target_end[1])), 0.0, float(height - 1))
            else:
                m_b = int(partner["m"])
                x0_b = float(partner["x"][0])
                y0_b = float(partner["y"][0])
                x1_b = float(partner["x"][m_b - 1])
                y1_b = float(partner["y"][m_b - 1])
                lo_jx = max(-20.0, 20.0 - min(x0_b, x1_b))
                hi_jx = min(20.0, float(width - 21) - max(x0_b, x1_b))
                lo_jy = max(-32.0, 140.0 - min(y0_b, y1_b))
                hi_jy = min(32.0, float(height - 141) - max(y0_b, y1_b))
                jx = float(round(_clamp(rng.gauss(0.0, 8.0), lo_jx, hi_jx))) if lo_jx <= hi_jx else 0.0
                jy = float(round(_clamp(rng.gauss(0.0, 12.0), lo_jy, hi_jy))) if lo_jy <= hi_jy else 0.0
                x0_b += jx
                x1_b += jx
                y0_b += jy
                y1_b += jy

            dx_b = x1_b - x0_b
            dy_b = y1_b - y0_b
            chord_b = max(1e-6, math.hypot(dx_b, dy_b))
            ux_b, uy_b = dx_b / chord_b, dy_b / chord_b

            for i in range(m_a):
                if i == 0:
                    rx, ry = int(round(x0_b)), int(round(y0_b))
                elif i == m_a - 1:
                    rx, ry = int(round(x1_b)), int(round(y1_b))
                else:
                    fx = _clamp(x0_b + s_a[i] * dx_b - d_syn[i] * chord_b * uy_b, 0.0, float(width - 1))
                    fy = _clamp(y0_b + s_a[i] * dy_b + d_syn[i] * chord_b * ux_b, 0.0, float(height - 1))
                    rx, ry = int(round(fx)), int(round(fy))
                sz_i = int(sz_active[i])
                samples.append(
                    TouchSample(
                        t_ms=float(ts_active[i]),
                        x=float(rx),
                        y=float(ry),
                        pressure=1.0,
                        size=round(sz_i / 100.0, 4),
                        touch_major=float(sz_i),
                        touch_minor=float(sz_i),
                    )
                )

        # Preserve authentic hardware mtk-tpd release debounce (dt_last ~ 13..34 ms)
        if len(dts_a) > m_a:
            last = samples[-1]
            dt_l = max(4, dt_last + rng.choice((-1, 0, 0, 1)))
            samples.append(
                TouchSample(
                    t_ms=float(ts_active[-1] + float(dt_l)),
                    x=last.x,
                    y=last.y,
                    pressure=1.0,
                    size=round(up_sz / 100.0, 4),
                    touch_major=float(up_sz),
                    touch_minor=float(up_sz),
                )
            )
        final_dir = _classify_direction(samples[-1].x - samples[0].x, samples[-1].y - samples[0].y)
        return TouchStroke(samples=samples, kind=kind, direction=final_dir)

    def synthesize_for_eval(
        self,
        dataset: str,
        n_users: int,
        strokes_per_user: int,
        seed: int = 2026,
    ) -> list[tuple[str, str, TouchStroke]]:
        """Generate mutually independent, user-consistent synthetic personas from training users.

        Draws strokes without replacement from each persona's shuffled deck per pass
        so session distributions match real users without duplicate-stroke artifacts.
        """
        if dataset == "infinix_x6815d":
            if self._infinix_bank is None:
                raise FileNotFoundError(f"Missing Infinix template bank: {DEFAULT_INFINIX_TEMPLATE_PATH}")
            swipes = self._infinix_bank["swipes"]
            rng = random.Random(seed)
            by_dir: dict[str, list[int]] = {}
            for idx, sw in enumerate(swipes):
                by_dir.setdefault(str(sw["dir"]), []).append(idx)
            for lst in by_dir.values():
                lst.sort(key=lambda i: (float(swipes[i]["disp"]), float(swipes[i]["ang"])))

            by_blk: dict[int, list[int]] = {}
            for idx, sw in enumerate(swipes):
                by_blk.setdefault(int(sw["blk"]), []).append(idx)
            blks = sorted(by_blk)
            out_inf: list[tuple[str, str, TouchStroke]] = []
            for u_i in range(n_users):
                blk_id = blks[u_i % len(blks)]
                pool = list(by_blk[blk_id])
                rng.shuffle(pool)
                uid = f"syn_inf_b{u_i:02d}"
                sid = f"syn_inf_s{u_i:02d}"
                pos = 0
                for _ in range(strokes_per_user):
                    if pos >= len(pool):
                        rng.shuffle(pool)
                        pos = 0
                    base_idx = pool[pos]
                    pos += 1
                    st = self._synthesize_infinix_stroke(rng, base_idx, swipes, by_dir, kind="eval_stroke")
                    out_inf.append((uid, sid, st))
            return out_inf

        if dataset not in self._bank["datasets"]:
            raise ValueError(f"Unknown dataset: {dataset}")
        ds = self._bank["datasets"][dataset]
        users = ds["users"]
        templates = ds["templates"]
        rng = random.Random(seed)

        order = list(range(len(users)))
        rng.shuffle(order)
        archetypes: list[tuple[int, bool]] = []
        pass_num = 0
        while len(archetypes) < n_users:
            for idx in order:
                archetypes.append((idx, pass_num > 0))
                if len(archetypes) >= n_users:
                    break
            rng.shuffle(order)
            pass_num += 1

        out: list[tuple[str, str, TouchStroke]] = []
        for syn_u_idx, (arch_idx, is_wrapped) in enumerate(archetypes):
            uid = f"syn_{dataset[:3]}_u{syn_u_idx:03d}"
            u_a = users[arch_idx]
            pool_a = list(u_a["t_indices"])
            tables = self._build_persona_rank_tables(templates, pool_a)

            # Without-replacement shuffled deck per persona
            deck = list(pool_a)
            rng.shuffle(deck)
            pos = 0
            for _ in range(strokes_per_user):
                if pos >= len(deck):
                    rng.shuffle(deck)
                    pos = 0
                base_idx = deck[pos]
                pos += 1
                base = templates[base_idx]
                sid = f"{uid}_d{base['c']}_dev{base['d']}"
                stroke = self._synthesize_dataset_stroke(
                    rng,
                    dataset,
                    base_idx,
                    persona_pool=pool_a,
                    persona_tables=tables,
                    mirror_x=False,
                )
                out.append((uid, sid, stroke))
        return out

    def synthesize_swipe(
        self,
        x0: float,
        y0: float,
        x1: float,
        y1: float,
        *,
        width: int = INFINIX_WIDTH,
        height: int = INFINIX_HEIGHT,
        duration_s: float | None = None,
        duration_ms: float | None = None,
        kind: str = "swipe",
    ) -> TouchStroke:
        """Convenience wrapper for InputDriver targeted swipes on Infinix 1080x2460."""
        dur_s = duration_s if duration_s is not None else (duration_ms / 1000.0 if duration_ms is not None else None)
        return self.swipe((x0, y0), (x1, y1), width=width, height=height, duration_s=dur_s, kind=kind)

    def synthesize_tap(
        self,
        x: float,
        y: float,
        *,
        width: int = INFINIX_WIDTH,
        height: int = INFINIX_HEIGHT,
        duration_ms: float | None = None,
    ) -> TouchStroke:
        """Convenience alias for `tap()`."""
        return self.tap(x, y, width=width, height=height, duration_ms=duration_ms)

    def synthesize_long_press(
        self,
        x: float,
        y: float,
        *,
        width: int = INFINIX_WIDTH,
        height: int = INFINIX_HEIGHT,
        duration_ms: float = 650.0,
    ) -> TouchStroke:
        """Convenience alias for `long_press()`."""
        return self.long_press(x, y, width=width, height=height, duration_ms=duration_ms)

    def swipe(
        self,
        start: tuple[float, float],
        end: tuple[float, float],
        width: int = INFINIX_WIDTH,
        height: int = INFINIX_HEIGHT,
        duration_s: float | None = None,
        kind: str = "swipe",
    ) -> TouchStroke:
        """Synthesize a production targeted human swipe from `start` to `end` on Infinix scale."""
        rng = self.rng
        x0 = _clamp(float(start[0]), 0.0, float(width - 1))
        y0 = _clamp(float(start[1]), 0.0, float(height - 1))
        x1 = _clamp(float(end[0]), 0.0, float(width - 1))
        y1 = _clamp(float(end[1]), 0.0, float(height - 1))
        dx = x1 - x0
        dy = y1 - y0
        disp = max(1.0, math.hypot(dx, dy))
        direction = _classify_direction(dx, dy)

        if self.hardware_profile == "infinix_mtk" and self._infinix_bank is not None:
            swipes = self._infinix_bank["swipes"]
            by_dir: dict[str, list[int]] = {}
            for idx, sw in enumerate(swipes):
                by_dir.setdefault(str(sw["dir"]), []).append(idx)
            for lst in by_dir.values():
                lst.sort(key=lambda i: (float(swipes[i]["disp"]), float(swipes[i]["ang"])))
            pool = by_dir.get(direction) or list(range(len(swipes)))
            base_idx = rng.choice(pool)
            return self._synthesize_infinix_stroke(
                rng, base_idx, swipes, by_dir,
                target_start=(x0, y0), target_end=(x1, y1),
                duration_s=duration_s, kind=kind, width=width, height=height,
            )

        ds_name = "bioident" if rng.random() < 0.70 else "touchalytics"
        ds = self._bank["datasets"][ds_name]
        templates = ds["templates"]
        dir_pool = self._indices[ds_name]["by_dir"].get(direction) or list(range(len(templates)))
        idx_a = rng.choice(dir_pool)
        idx_b = self._pick_macro_partner(rng, templates, idx_a, dir_pool)
        tmpl_a = templates[idx_a]
        tmpl_b = templates[idx_b]
        dev_a = ds["devices"][str(tmpl_a["d"])]
        dev_b = ds["devices"][str(tmpl_b["d"])]

        ts_a, xps_a, yps_a, ps_a, as_a, m_a = _unpack_template(tmpl_a, dev_a)
        _, _, _, ps_b, as_b, m_b = _unpack_template(tmpl_b, dev_b)
        u_a, s_a, d_a = _active_chord_projection(ts_a, xps_a, yps_a, m_a)

        # Determine active timestamps
        if duration_s is not None:
            target_total_ms = _clamp(float(duration_s) * 1000.0, 55.0, 2400.0)
            bio_devs = self._bank["datasets"]["bioident"]["devices"]
            vsync_prof = bio_devs.get("7") or next(iter(bio_devs.values()))
            ts_active, dt_last = self._sample_markov_times(rng, vsync_prof, max(42.0, target_total_ms - 6.0), min_active_pts=5)
            scale_t = max(40.0, target_total_ms - min(dt_last, 14)) / max(1.0, ts_active[-1])
            ts_active = [0.0] + [max(1.0, float(round(t * scale_t))) for t in ts_active[1:]]
            for i in range(1, len(ts_active)):
                if ts_active[i] <= ts_active[i - 1]:
                    ts_active[i] = ts_active[i - 1] + 1.0
            dt_last = max(1, min(18, int(round(target_total_ms - ts_active[-1]))))
            u_syn = [t / max(1.0, ts_active[-1]) for t in ts_active]
            s_use = _interp_1d(u_a, s_a, u_syn)
            d_use = _interp_1d(u_a, d_a, u_syn)
        else:
            ts_active = list(ts_a[:m_a])
            # Scale duration gently by persona speed while keeping integer ms
            if abs(self._prod_speed_scale - 1.0) > 0.02:
                ts_active = [0.0] + [max(1.0, float(round(t * self._prod_speed_scale))) for t in ts_active[1:]]
                for i in range(1, len(ts_active)):
                    if ts_active[i] <= ts_active[i - 1]:
                        ts_active[i] = ts_active[i - 1] + 1.0
            dt_last = max(1, min(20, int(rng.choice(dev_a["dt_last"]))))
            u_syn = u_a
            s_use = list(s_a)
            d_use = list(d_a)

        # Smooth arc blend between A and B
        arc_a = float(tmpl_a.get("arc", 0.0))
        arc_b = float(tmpl_b.get("arc", 0.0))
        delta_arc = _clamp((arc_b - arc_a) * rng.uniform(0.25, 0.65), -0.09, 0.09)
        m_pts = len(u_syn)
        d_use = [
            _clamp(d_use[i] + delta_arc * 6.0 * u_syn[i] * (1.0 - u_syn[i]), -0.22, 0.22)
            if 0 < i < m_pts - 1 else 0.0
            for i in range(m_pts)
        ]

        # Viscoelastic pressure/size scaled to Infinix X6815D physical bands
        p_raw, a_raw = _rank_resample_pair(ps_b[:m_b], as_b[:m_b], m_pts)
        if not p_raw:
            p_raw = ps_a[:m_pts]
            a_raw = as_a[:m_pts]
        p_mean_raw = sum(p_raw) / max(1, len(p_raw))
        a_mean_raw = sum(a_raw) / max(1, len(a_raw))
        p_target = _clamp(self._prod_pressure_base + rng.gauss(0.0, 0.05), 0.22, 0.68)
        a_target = _clamp(self._prod_size_base + rng.gauss(0.0, 0.025), 0.07, 0.28)
        p_scale = p_target / max(0.08, p_mean_raw)
        a_scale = a_target / max(0.03, a_mean_raw)
        aspect_ratio = _clamp(rng.gauss(0.86, 0.04), 0.76, 0.96)

        ux, uy = dx / disp, dy / disp
        samples: list[TouchSample] = []
        for i in range(m_pts):
            sv = 0.0 if i == 0 else (1.0 if i == m_pts - 1 else s_use[i])
            dv = d_use[i]
            px = _clamp(x0 + sv * dx - dv * disp * uy, 0.0, float(width - 1))
            py = _clamp(y0 + sv * dy + dv * disp * ux, 0.0, float(height - 1))
            pv = _quantize_step(p_raw[i] * p_scale, INFINIX_PRESSURE_STEP, 0.15, 0.85)
            av = _quantize_step(a_raw[i] * a_scale, INFINIX_SIZE_STEP, 0.04, 0.35)
            tmaj = round(av * 100.0, 2)
            samples.append(
                TouchSample(
                    t_ms=float(ts_active[i]),
                    x=round(px, 2),
                    y=round(py, 2),
                    pressure=pv,
                    size=av,
                    touch_major=tmaj,
                    touch_minor=round(tmaj * aspect_ratio, 2),
                )
            )

        # Guarantee non-constant pressure & size across the gesture
        if all(s.pressure == samples[0].pressure for s in samples) and len(samples) >= 3:
            mid = len(samples) // 2
            sm = samples[mid]
            npv = _quantize_step(sm.pressure + 0.035, INFINIX_PRESSURE_STEP, 0.15, 0.85)
            samples[mid] = TouchSample(sm.t_ms, sm.x, sm.y, npv, sm.size, sm.touch_major, sm.touch_minor)
        if all(s.size == samples[0].size for s in samples) and len(samples) >= 3:
            mid = len(samples) // 2
            sm = samples[mid]
            nav = _quantize_step(sm.size + 0.02, INFINIX_SIZE_STEP, 0.04, 0.35)
            tmaj = round(nav * 100.0, 2)
            samples[mid] = TouchSample(sm.t_ms, sm.x, sm.y, sm.pressure, nav, tmaj, round(tmaj * aspect_ratio, 2))

        last = samples[-1]
        samples.append(
            TouchSample(
                t_ms=float(ts_active[-1] + max(1, dt_last)),
                x=last.x,
                y=last.y,
                pressure=last.pressure,
                size=last.size,
                touch_major=last.touch_major,
                touch_minor=last.touch_minor,
            )
        )
        return TouchStroke(samples=samples, kind=kind, direction=direction)

    def feed_swipe(
        self,
        width: int = INFINIX_WIDTH,
        height: int = INFINIX_HEIGHT,
        direction: str = "up",
    ) -> TouchStroke:
        """Synthesize a natural vertical/horizontal feed swipe on Infinix X6815D scale."""
        rng = self.rng
        d = direction.lower()
        if d == "up":
            x0 = _clamp(rng.gauss(self._prod_thumb_x * width, 0.08 * width), 0.18 * width, 0.84 * width)
            y0 = _clamp(rng.gauss(0.75 * height, 0.055 * height), 0.60 * height, 0.86 * height)
            x1 = _clamp(x0 + rng.gauss(14.0, 48.0), 0.12 * width, 0.88 * width)
            y1 = _clamp(y0 - rng.uniform(0.34, 0.56) * height, 0.14 * height, 0.44 * height)
        elif d == "down":
            x0 = _clamp(rng.gauss(self._prod_thumb_x * width, 0.08 * width), 0.18 * width, 0.84 * width)
            y0 = _clamp(rng.gauss(0.28 * height, 0.055 * height), 0.15 * height, 0.42 * height)
            x1 = _clamp(x0 + rng.gauss(-10.0, 45.0), 0.12 * width, 0.88 * width)
            y1 = _clamp(y0 + rng.uniform(0.32, 0.52) * height, 0.56 * height, 0.86 * height)
        elif d == "left":
            x0 = _clamp(rng.gauss(0.78 * width, 0.06 * width), 0.62 * width, 0.90 * width)
            y0 = _clamp(rng.gauss(0.54 * height, 0.10 * height), 0.25 * height, 0.78 * height)
            x1 = _clamp(x0 - rng.uniform(0.45, 0.68) * width, 0.08 * width, 0.36 * width)
            y1 = _clamp(y0 + rng.gauss(0.0, 40.0), 0.20 * height, 0.82 * height)
        elif d == "right":
            x0 = _clamp(rng.gauss(0.22 * width, 0.06 * width), 0.10 * width, 0.38 * width)
            y0 = _clamp(rng.gauss(0.54 * height, 0.10 * height), 0.25 * height, 0.78 * height)
            x1 = _clamp(x0 + rng.uniform(0.45, 0.68) * width, 0.62 * width, 0.92 * width)
            y1 = _clamp(y0 + rng.gauss(0.0, 40.0), 0.20 * height, 0.82 * height)
        else:
            raise ValueError(f"Unsupported feed_swipe direction: {direction}")

        return self.swipe((x0, y0), (x1, y1), width=width, height=height, duration_s=None, kind="feed_swipe")

    def tap(
        self,
        x: float,
        y: float,
        width: int = INFINIX_WIDTH,
        height: int = INFINIX_HEIGHT,
        duration_ms: float | None = None,
    ) -> TouchStroke:
        """Synthesize a real human tap with micro-drift and realistic contact pulse."""
        rng = self.rng
        if self.hardware_profile == "infinix_mtk" and self._infinix_bank is not None and self._infinix_bank.get("taps"):
            tmpl = rng.choice(self._infinix_bank["taps"])
            dts = tmpl["dt"]
            dxs = tmpl["dx"]
            dys = tmpl["dy"]
            szs = tmpl["sz"]
            bx = _clamp(float(round(x)), 0.0, float(width - 1))
            by = _clamp(float(round(y)), 0.0, float(height - 1))
            ts: list[float] = []
            acc = 0.0
            for d in dts:
                acc += float(d)
                ts.append(acc)
            if duration_ms is not None and ts[-1] > 1.0:
                sc = _clamp(float(duration_ms), 35.0, 260.0) / ts[-1]
                ts = [0.0] + [float(max(1, int(round(t * sc)))) for t in ts[1:]]
            samples_inf: list[TouchSample] = []
            for i in range(len(ts)):
                rx = _clamp(bx + float(dxs[i]), 0.0, float(width - 1))
                ry = _clamp(by + float(dys[i]), 0.0, float(height - 1))
                sz_i = max(1, min(15, int(szs[i]) + rng.choice((-1, 0, 0, 1))))
                samples_inf.append(
                    TouchSample(
                        t_ms=ts[i],
                        x=float(int(round(rx))),
                        y=float(int(round(ry))),
                        pressure=1.0,
                        size=round(sz_i / 100.0, 4),
                        touch_major=float(sz_i),
                        touch_minor=float(sz_i),
                    )
                )
            return TouchStroke(samples=samples_inf, kind="tap", direction="tap")
        dur = (
            _clamp(float(duration_ms), 40.0, 220.0)
            if duration_ms is not None
            else _clamp(math.exp(rng.gauss(math.log(82.0), 0.26)), 45.0, 140.0)
        )
        n_moves = int(_clamp(round((dur - 16.0) / 16.67), 2, 8))

        ts: list[float] = [0.0]
        dt_last = rng.randint(1, 8)
        active_span = max(24.0, dur - dt_last)
        weights = [rng.uniform(0.75, 1.25) for _ in range(n_moves)]
        w_sum = sum(weights)
        acc = 0.0
        for w_i in weights:
            acc += (w_i / w_sum) * active_span
            t_next = max(ts[-1] + 4.0, float(round(acc)))
            ts.append(t_next)
        up_t = max(ts[-1] + 1.0, float(round(dur)))
        if up_t - ts[-1] > 18.0:
            up_t = ts[-1] + rng.randint(2, 10)
        ts.append(up_t)

        drift_total = rng.uniform(0.6, 5.4)
        drift_ang = rng.uniform(0.0, 2.0 * math.pi)
        dx_tot = math.cos(drift_ang) * drift_total
        dy_tot = math.sin(drift_ang) * drift_total

        p_peak = _clamp(self._prod_pressure_base + rng.gauss(0.06, 0.08), 0.24, 0.80)
        a_peak = _clamp(self._prod_size_base + rng.gauss(0.02, 0.03), 0.08, 0.32)
        t_peak_u = rng.uniform(0.32, 0.54)
        aspect_ratio = _clamp(rng.gauss(0.86, 0.04), 0.76, 0.96)

        t_end = max(1.0, ts[-1])
        samples: list[TouchSample] = []
        for i in range(len(ts) - 1):
            u = ts[i] / t_end
            if u <= t_peak_u:
                env = 0.35 + 0.65 * math.sin((u / max(1e-6, t_peak_u)) * (math.pi / 2.0))
            else:
                env = 0.40 + 0.60 * math.cos(((u - t_peak_u) / max(1e-6, 1.0 - t_peak_u)) * (math.pi / 2.0))
            jitter_x = rng.gauss(0.0, 0.35) if i > 0 else 0.0
            jitter_y = rng.gauss(0.0, 0.35) if i > 0 else 0.0
            cx = _clamp(float(x) + dx_tot * (u ** 0.85) + jitter_x, 0.0, float(width - 1))
            cy = _clamp(float(y) + dy_tot * (u ** 0.85) + jitter_y, 0.0, float(height - 1))
            pv = _quantize_step(p_peak * env, INFINIX_PRESSURE_STEP, 0.15, 0.85)
            av = _quantize_step(a_peak * (0.55 + 0.45 * env), INFINIX_SIZE_STEP, 0.04, 0.35)
            tmaj = round(av * 100.0, 2)
            samples.append(
                TouchSample(
                    t_ms=float(ts[i]),
                    x=round(cx, 2),
                    y=round(cy, 2),
                    pressure=pv,
                    size=av,
                    touch_major=tmaj,
                    touch_minor=round(tmaj * aspect_ratio, 2),
                )
            )

        max_d = max(math.hypot(s.x - samples[0].x, s.y - samples[0].y) for s in samples)
        if max_d < 0.5 and len(samples) >= 2:
            s_last = samples[-1]
            nx = _clamp(samples[0].x + math.cos(drift_ang) * 1.2, 0.0, float(width - 1))
            ny = _clamp(samples[0].y + math.sin(drift_ang) * 1.2, 0.0, float(height - 1))
            samples[-1] = TouchSample(s_last.t_ms, round(nx, 2), round(ny, 2), s_last.pressure, s_last.size, s_last.touch_major, s_last.touch_minor)

        last = samples[-1]
        samples.append(
            TouchSample(
                t_ms=float(ts[-1]),
                x=last.x,
                y=last.y,
                pressure=last.pressure,
                size=last.size,
                touch_major=last.touch_major,
                touch_minor=last.touch_minor,
            )
        )
        return TouchStroke(samples=samples, kind="tap", direction="tap")

    def long_press(
        self,
        x: float,
        y: float,
        width: int = INFINIX_WIDTH,
        height: int = INFINIX_HEIGHT,
        duration_ms: float = 650.0,
    ) -> TouchStroke:
        """Synthesize a human long press with viscoelastic ramp, 8-12 Hz tremor, and slow drift."""
        rng = self.rng
        dur = _clamp(float(duration_ms), 400.0, 3500.0)
        dt_last = rng.randint(2, 12)
        active_end = dur - dt_last

        ts: list[float] = [0.0]
        t_cur = float(rng.randint(16, 42))
        while t_cur < active_end:
            ts.append(t_cur)
            step = 33 if rng.random() < 0.06 else rng.choice((16, 17, 17))
            t_cur += float(step)
        if ts[-1] < active_end - 4.0:
            ts.append(float(round(active_end)))
        ts.append(float(round(ts[-1] + dt_last)))

        drift_ang = rng.uniform(0.0, 2.0 * math.pi)
        drift_mag = rng.uniform(1.2, 6.5)
        tremor_freq = rng.uniform(8.5, 11.5) / 1000.0
        tremor_phase = rng.uniform(0.0, 2.0 * math.pi)
        p_hold = _clamp(self._prod_pressure_base + rng.gauss(0.08, 0.07), 0.25, 0.80)
        a_hold = _clamp(self._prod_size_base + rng.gauss(0.03, 0.03), 0.08, 0.33)
        aspect_ratio = _clamp(rng.gauss(0.86, 0.04), 0.76, 0.96)

        ou_x = 0.0
        ou_y = 0.0
        ou_p = 0.0
        samples: list[TouchSample] = []
        for i in range(len(ts) - 1):
            t_i = ts[i]
            u = t_i / max(1.0, active_end)
            if t_i < 65.0:
                env = 0.40 + 0.60 * math.sin((t_i / 65.0) * (math.pi / 2.0))
            elif active_end - t_i < 45.0:
                env = 0.55 + 0.45 * ((active_end - t_i) / 45.0)
            else:
                env = 1.0 + 0.04 * math.sin(u * math.pi)

            if i > 0:
                ou_x = 0.72 * ou_x + rng.gauss(0.0, 0.30)
                ou_y = 0.72 * ou_y + rng.gauss(0.0, 0.30)
                ou_p = 0.80 * ou_p + rng.gauss(0.0, 0.012)
            trem_x = 0.45 * math.sin(2.0 * math.pi * tremor_freq * t_i + tremor_phase)
            trem_y = 0.45 * math.cos(2.0 * math.pi * tremor_freq * t_i + tremor_phase * 0.7)

            cx = _clamp(float(x) + math.cos(drift_ang) * drift_mag * u + ou_x + trem_x, 0.0, float(width - 1))
            cy = _clamp(float(y) + math.sin(drift_ang) * drift_mag * u + ou_y + trem_y, 0.0, float(height - 1))
            pv = _quantize_step(p_hold * env + ou_p, INFINIX_PRESSURE_STEP, 0.15, 0.85)
            av = _quantize_step(a_hold * (0.65 + 0.35 * env), INFINIX_SIZE_STEP, 0.04, 0.35)
            tmaj = round(av * 100.0, 2)
            samples.append(
                TouchSample(
                    t_ms=float(t_i),
                    x=round(cx, 2),
                    y=round(cy, 2),
                    pressure=pv,
                    size=av,
                    touch_major=tmaj,
                    touch_minor=round(tmaj * aspect_ratio, 2),
                )
            )

        last = samples[-1]
        samples.append(
            TouchSample(
                t_ms=float(ts[-1]),
                x=last.x,
                y=last.y,
                pressure=last.pressure,
                size=last.size,
                touch_major=last.touch_major,
                touch_minor=last.touch_minor,
            )
        )
        return TouchStroke(samples=samples, kind="long_press", direction="tap")

"""Build compact lossless touch template bank strictly from EVEN-hash training users.

Reads BioIdent and Touchalytics raw CSVs, enforces the sealed split rule
(`hashlib.sha256(uid.encode("utf-8")).digest()[0] % 2 == 0` ONLY), extracts
per-device exact sensor ladders (`p_levels`, `a_levels`), per-device Markov
timing models, per-user persona metadata, tap priors, and un-thinned compact
templates, and writes `robotapp/data/touch_templates.json.gz` (<= 2 MB).
"""

from __future__ import annotations

import collections
import csv
import gzip
import hashlib
import json
import math
import random
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
DATASETS_DIR = REPO_ROOT / "data" / "detect" / "datasets"
OUT_PATH = REPO_ROOT / "robotapp" / "data" / "touch_templates.json.gz"

SCREEN_W = 1080.0
SCREEN_H = 2460.0

TOUCHALYTICS_PHONE_DIMS: dict[int, tuple[float, float]] = {
    0: (320.0, 533.0),
    1: (320.0, 533.0),
    2: (320.0, 533.0),
    3: (320.0, 533.0),
    4: (320.0, 533.0),
}


def is_eval_user(user_id: str) -> bool:
    """Sealed split rule: True = held-out evaluation human (NEVER touched here)."""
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


def _dt_bin(dt: int) -> int:
    if dt <= 0:
        return 0
    if dt <= 40:
        return dt
    if dt <= 80:
        return ((dt + 2) // 5) * 5
    return min(200, ((dt + 5) // 10) * 10)


def _compress_counter(cnt: collections.Counter[int], top_k: int = 48) -> list[list[int]]:
    return [[int(k), int(v)] for k, v in cnt.most_common(top_k)]


def _load_bioident_devices(base: Path) -> dict[int, tuple[float, float]]:
    devices: dict[int, tuple[float, float]] = {}
    with (base / "devices.csv").open(encoding="utf-8") as f:
        for row in csv.DictReader(f):
            w_s, h_s = row["resolution"].split("x")
            devices[int(row["device_id"])] = (float(w_s), float(h_s))
    return devices


def _process_dataset(
    dataset: str,
    *,
    max_templates_per_user: int,
    rng: random.Random,
    allow_user: Any | None = None,
) -> tuple[dict[str, Any], list[dict[str, float]]]:
    """Ingest training users of one dataset (strictly even-hash users by default)."""
    is_allowed = allow_user if allow_user is not None else (lambda uid: not is_eval_user(uid))
    raw_by_user: dict[str, list[dict[str, Any]]] = collections.defaultdict(list)
    tap_stats: list[dict[str, float]] = []

    dev_meta: dict[int, dict[str, Any]] = {}
    dev_p_vals: dict[int, set[float]] = collections.defaultdict(set)
    dev_a_vals: dict[int, set[float]] = collections.defaultdict(set)
    dev_subpix: dict[int, list[int]] = collections.defaultdict(lambda: [0, 0, 0])
    dev_up_same: dict[int, list[int]] = collections.defaultdict(lambda: [0, 0, 0, 0])
    dev_dt0_tiers: dict[int, dict[str, list[int]]] = collections.defaultdict(
        lambda: {"short": [], "med": [], "long": []}
    )
    dev_dt_last: dict[int, list[int]] = collections.defaultdict(list)
    dev_dt_mid_start: dict[int, collections.Counter[int]] = collections.defaultdict(collections.Counter)
    dev_dt_markov: dict[int, dict[int, collections.Counter[int]]] = collections.defaultdict(
        lambda: collections.defaultdict(collections.Counter)
    )

    if dataset == "bioident":
        bio_dir = DATASETS_DIR / "bioident"
        devices = _load_bioident_devices(bio_dir)
        csv_path = bio_dir / "rawdata.csv"
        skip_hdr = True
    elif dataset == "touchalytics":
        devices = dict(TOUCHALYTICS_PHONE_DIMS)
        csv_path = DATASETS_DIR / "touchalytics" / "data" / "data.csv"
        skip_hdr = False
    else:
        raise ValueError(f"Unknown dataset: {dataset}")

    def _finish_stroke(
        uid: str,
        dev: int,
        doc: str,
        ori: int,
        w_eff: float,
        h_eff: float,
        pts: list[tuple[float, int, float, float, float, float]],
    ) -> None:
        assert is_allowed(uid), f"LEAKAGE VIOLATION: disallowed user {uid}"
        if len(pts) < 2:
            return
        t0 = pts[0][0]
        dur = pts[-1][0] - t0
        ts = [pt[0] - t0 for pt in pts]
        if any(ts[i + 1] < ts[i] for i in range(len(ts) - 1)):
            return

        # Match exact evaluator coordinate scaling to [0, SCREEN_W-1] x [0, SCREEN_H-1]
        sx = SCREEN_W / max(1.0, w_eff)
        sy = SCREEN_H / max(1.0, h_eff)
        x_pxs = [max(0.0, min(SCREEN_W - 1.0, pt[2] * sx)) for pt in pts]
        y_pxs = [max(0.0, min(SCREEN_H - 1.0, pt[3] * sy)) for pt in pts]
        xns = [x / SCREEN_W for x in x_pxs]
        yns = [y / SCREEN_H for y in y_pxs]
        dx_px = x_pxs[-1] - x_pxs[0]
        dy_px = y_pxs[-1] - y_pxs[0]
        disp_px = math.hypot(dx_px, dy_px)

        # Record real tap statistics from short low-displacement touches
        if 25.0 <= dur <= 220.0 and 2 <= len(pts) <= 12 and disp_px < 25.0:
            ps = [max(0.001, min(1.5, pt[4])) for pt in pts]
            as_ = [max(0.001, min(1.5, pt[5])) for pt in pts]
            max_drift = max(
                math.hypot(x_pxs[i] - x_pxs[0], y_pxs[i] - y_pxs[0])
                for i in range(len(pts))
            )
            tap_stats.append({
                "dur_ms": round(dur, 1),
                "n_pts": len(pts),
                "drift_px": round(max_drift, 2),
                "p_max": round(max(ps), 4),
                "p_start": round(ps[0], 4),
                "a_max": round(max(as_), 4),
            })
            return

        if len(pts) < 5 or dur < 40.0 or dur > 2500.0 or disp_px < 80.0:
            return

        w0, h0 = devices.get(dev, (720.0, 1280.0))
        if dev not in dev_meta:
            dev_meta[dev] = {
                "w": float(min(w0, h0)),
                "h": float(max(w0, h0)),
                "orient_mode": dataset,
            }
        sp = dev_subpix[dev]
        p_raws: list[float] = []
        a_raws: list[float] = []
        for pt in pts:
            if abs(pt[2] - round(pt[2])) > 1e-4:
                sp[0] += 1
            if abs(pt[3] - round(pt[3])) > 1e-4:
                sp[1] += 1
            sp[2] += 1
            # Preserve EXACT lossless float values from CSV (no rounding artifact!)
            p_val = max(0.001, min(1.5, float(pt[4])))
            a_val = max(0.001, min(1.5, float(pt[5])))
            p_raws.append(p_val)
            a_raws.append(a_val)
            dev_p_vals[dev].add(p_val)
            dev_a_vals[dev].add(a_val)

        us = dev_up_same[dev]
        us[0] += int(abs(x_pxs[-1] - x_pxs[-2]) < 1e-4 and abs(y_pxs[-1] - y_pxs[-2]) < 1e-4)
        us[1] += int(abs(p_raws[-1] - p_raws[-2]) < 1e-6)
        us[2] += int(abs(a_raws[-1] - a_raws[-2]) < 1e-6)
        us[3] += 1

        dts = [int(round(ts[i + 1] - ts[i])) for i in range(len(ts) - 1)]
        tier = "short" if dur < 220.0 else ("med" if dur < 600.0 else "long")
        dev_dt0_tiers[dev][tier].append(dts[0])
        dev_dt_last[dev].append(dts[-1])
        dt_mids = dts[1:-1]
        if dt_mids:
            dev_dt_mid_start[dev][dt_mids[0]] += 1
            for j in range(len(dt_mids) - 1):
                dev_dt_markov[dev][_dt_bin(dt_mids[j])][dt_mids[j + 1]] += 1

        raw_by_user[uid].append({
            "uid": uid,
            "d": dev,
            "o": ori,
            "c": doc,
            "dir": classify_direction(dx_px, dy_px),
            "dur": int(round(dur)),
            "disp": round(disp_px, 1),
            "ts": [int(round(t_i)) for t_i in ts],
            "xps": [0.0 if v == 0.0 else (SCREEN_W - 1.0 if v >= SCREEN_W - 1.0 else round(v, 3)) for v in x_pxs],
            "yps": [0.0 if v == 0.0 else (SCREEN_H - 1.0 if v >= SCREEN_H - 1.0 else round(v, 3)) for v in y_pxs],
            "ps": p_raws,
            "as": a_raws,
        })

    cur_pts: list[tuple[float, int, float, float, float, float]] = []
    cur_meta: tuple[str, int, str, int, float, float] | None = None
    with csv_path.open(encoding="utf-8") as f:
        r = csv.reader(f)
        if skip_hdr:
            next(r)
        for row in r:
            if len(row) < 10:
                continue
            try:
                dev = int(row[0])
                uid = f"{'bio' if dataset == 'bioident' else 'ta'}_{int(row[1])}"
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
            if not is_allowed(uid):
                continue
            w0, h0 = devices.get(dev, (720.0, 1280.0))
            if dataset == "bioident":
                w_eff, h_eff = (max(w0, h0), min(w0, h0)) if ori == 1 else (min(w0, h0), max(w0, h0))
            else:
                w_eff, h_eff = (h0, w0) if ori == 2 else (w0, h0)
            if act == 0:
                cur_pts = [(t, act, x, y, p, a)]
                cur_meta = (uid, dev, doc, ori, w_eff, h_eff)
            elif cur_meta is not None and cur_meta[0] == uid:
                cur_pts.append((t, act, x, y, p, a))
                if act == 1:
                    _finish_stroke(*cur_meta, cur_pts)
                    cur_pts = []
                    cur_meta = None

    # Build exact lossless level tables per device
    dev_p_list: dict[int, list[float]] = {d: sorted(vals) for d, vals in dev_p_vals.items()}
    dev_a_list: dict[int, list[float]] = {d: sorted(vals) for d, vals in dev_a_vals.items()}
    dev_p_idx: dict[int, dict[float, int]] = {
        d: {v: i for i, v in enumerate(lvls)} for d, lvls in dev_p_list.items()
    }
    dev_a_idx: dict[int, dict[float, int]] = {
        d: {v: i for i, v in enumerate(lvls)} for d, lvls in dev_a_list.items()
    }

    even_user_ids = sorted(raw_by_user.keys())
    for uid in even_user_ids:
        assert is_allowed(uid), f"LEAKAGE VIOLATION: {uid}"

    templates: list[dict[str, Any]] = []
    users_out: list[dict[str, Any]] = []
    bucket_accum: dict[str, list[list[float]]] = collections.defaultdict(list)
    bucket_arc_accum: dict[str, list[float]] = collections.defaultdict(list)

    for u_idx, uid in enumerate(even_user_ids):
        u_all = raw_by_user[uid]
        if len(u_all) > max_templates_per_user:
            chosen = rng.sample(u_all, max_templates_per_user)
        else:
            chosen = list(u_all)

        t_indices: list[int] = []
        dev_counts: collections.Counter[int] = collections.Counter()
        for st in chosen:
            t_idx = len(templates)
            t_indices.append(t_idx)
            dev = st["d"]
            dev_counts[dev] += 1

            ts = st["ts"]
            xps = st["xps"]
            yps = st["yps"]
            ps = st["ps"]
            as_ = st["as"]
            n = len(ts)
            dts = [0] + [ts[i] - ts[i - 1] for i in range(1, n)]
            p_idxs = [dev_p_idx[dev][v] for v in ps]
            a_idxs = [dev_a_idx[dev][v] for v in as_]

            # Active count & peak speed timing + isotropic pixel arc mean & chord angle for matching
            has_dup_up = (
                n >= 4
                and abs(xps[-1] - xps[-2]) < 1e-4
                and abs(yps[-1] - yps[-2]) < 1e-4
            )
            m_act = n - 1 if has_dup_up else n
            t_act = max(1.0, float(ts[m_act - 1] - ts[0]))
            x0_p, y0_p = xps[0], yps[0]
            dx_p = xps[m_act - 1] - xps[0]
            dy_p = yps[m_act - 1] - yps[0]
            chord_p = max(1e-6, math.hypot(dx_p, dy_p))
            ux_p, uy_p = dx_p / chord_p, dy_p / chord_p
            ang_p = math.atan2(dy_p, dx_p)

            best_v = -1.0
            t_peak = 0.4
            perp_sum = 0.0
            for k_i in range(m_act):
                rx = xps[k_i] - x0_p
                ry = yps[k_i] - y0_p
                perp_sum += (-rx * uy_p + ry * ux_p) / chord_p
                if k_i + 1 < m_act:
                    dt_k = max(1.0, float(ts[k_i + 1] - ts[k_i]))
                    v_k = math.hypot(xps[k_i + 1] - xps[k_i], yps[k_i + 1] - yps[k_i]) / dt_k
                    if v_k > best_v:
                        best_v = v_k
                        t_peak = float(ts[k_i] - ts[0]) / t_act
            arc_mean = perp_sum / max(1, m_act)

            bkey = f"{dev}_{st['o']}_{st['dir']}"
            bucket_accum[bkey].append([
                xps[0] / SCREEN_W, yps[0] / SCREEN_H,
                (xps[-1] - xps[0]) / SCREEN_W, (yps[-1] - yps[0]) / SCREEN_H,
                math.log(max(40.0, float(st["dur"]))),
            ])
            bucket_arc_accum[bkey].append(arc_mean)

            # Compact columnar storage in exact pixel coords [dts, xps, yps, p_idxs, a_idxs]
            templates.append({
                "u": u_idx,
                "d": dev,
                "o": st["o"],
                "c": st["c"],
                "dir": st["dir"],
                "dur": st["dur"],
                "disp": st["disp"],
                "m": m_act,
                "tp": round(t_peak, 3),
                "arc": round(arc_mean, 4),
                "ang": round(ang_p, 3),
                "dt": dts,
                "xp": xps,
                "yp": yps,
                "pi": p_idxs,
                "ai": a_idxs,
            })

        users_out.append({
            "uid": uid,
            "t_indices": t_indices,
            "dev_ids": sorted(dev_counts.keys()),
            "n_total_even": len(u_all),
        })

    bucket_means: dict[str, list[float]] = {}
    bucket_arc_means: dict[str, float] = {}
    for bkey, rows in bucket_accum.items():
        m = len(rows)
        bucket_means[bkey] = [round(sum(r[k] for r in rows) / m, 5) for k in range(5)]
        arcs = bucket_arc_accum[bkey]
        bucket_arc_means[bkey] = round(sum(arcs) / max(1, len(arcs)), 5)

    devices_out: dict[str, Any] = {}
    for dev, meta in sorted(dev_meta.items()):
        sp = dev_subpix[dev]
        tot_sp = max(1, sp[2])
        us = dev_up_same[dev]
        tot_us = max(1, us[3])

        def _sample_pool(vals: list[int], cap: int = 300) -> list[int]:
            if not vals:
                return [17]
            if len(vals) <= cap:
                return sorted(vals)
            svals = sorted(vals)
            return [svals[int(k * (len(svals) - 1) / (cap - 1))] for k in range(cap)]

        markov_out = {
            str(prev_b): _compress_counter(cnt, top_k=48)
            for prev_b, cnt in sorted(dev_dt_markov[dev].items())
            if sum(cnt.values()) >= 2
        }
        devices_out[str(dev)] = {
            "w": meta["w"],
            "h": meta["h"],
            "orient_mode": meta["orient_mode"],
            "subpix_x": round(sp[0] / tot_sp, 4),
            "subpix_y": round(sp[1] / tot_sp, 4),
            "p_levels": dev_p_list[dev],
            "a_levels": dev_a_list[dev],
            "up_same_xy": round(us[0] / tot_us, 4),
            "up_same_p": round(us[1] / tot_us, 4),
            "up_same_a": round(us[2] / tot_us, 4),
            "dt0_short": _sample_pool(dev_dt0_tiers[dev]["short"], 200),
            "dt0_med": _sample_pool(dev_dt0_tiers[dev]["med"], 200),
            "dt0_long": _sample_pool(dev_dt0_tiers[dev]["long"], 200),
            "dt_last": _sample_pool(dev_dt_last[dev], 300),
            "dt_mid_start": _compress_counter(dev_dt_mid_start[dev], top_k=48),
            "dt_mid_markov": markov_out,
        }

    ds_obj = {
        "even_user_ids": even_user_ids,
        "devices": devices_out,
        "users": users_out,
        "bucket_means": bucket_means,
        "bucket_arc_means": bucket_arc_means,
        "templates": templates,
    }
    return ds_obj, tap_stats


def build_templates(
    out_path: Path = OUT_PATH,
    *,
    bio_per_user: int = 120,
    ta_per_user: int = 125,
    seed: int = 20261207,
) -> dict[str, Any]:
    rng = random.Random(seed)
    bio_obj, bio_taps = _process_dataset("bioident", max_templates_per_user=bio_per_user, rng=rng)
    ta_obj, ta_taps = _process_dataset("touchalytics", max_templates_per_user=ta_per_user, rng=rng)

    all_taps = bio_taps + ta_taps
    if all_taps:
        durs = sorted(t["dur_ms"] for t in all_taps)
        drifts = sorted(t["drift_px"] for t in all_taps)
        npts = sorted(t["n_pts"] for t in all_taps)
        tap_priors = {
            "n_samples": len(all_taps),
            "dur_ms_p10": durs[int(0.10 * (len(durs) - 1))],
            "dur_ms_p50": durs[int(0.50 * (len(durs) - 1))],
            "dur_ms_p90": durs[int(0.90 * (len(durs) - 1))],
            "drift_px_p50": drifts[int(0.50 * (len(drifts) - 1))],
            "drift_px_p90": drifts[int(0.90 * (len(drifts) - 1))],
            "n_pts_p50": npts[int(0.50 * (len(npts) - 1))],
        }
    else:
        tap_priors = {
            "n_samples": 0,
            "dur_ms_p10": 48.0,
            "dur_ms_p50": 82.0,
            "dur_ms_p90": 135.0,
            "drift_px_p50": 2.1,
            "drift_px_p90": 5.2,
            "n_pts_p50": 4,
        }

    bank = {
        "version": 2,
        "split_rule": "sha256(uid)[0] % 2 == 0",
        "screen_ref": [int(SCREEN_W), int(SCREEN_H)],
        "datasets": {
            "bioident": bio_obj,
            "touchalytics": ta_obj,
        },
        "tap_priors": tap_priors,
    }

    out_path.parent.mkdir(parents=True, exist_ok=True)
    raw = json.dumps(bank, separators=(",", ":")).encode("utf-8")
    with gzip.open(out_path, "wb", compresslevel=9) as f:
        f.write(raw)

    size_bytes = out_path.stat().st_size
    summary = {
        "out_path": str(out_path),
        "size_bytes": size_bytes,
        "size_mb": round(size_bytes / (1024 * 1024), 4),
        "bioident_even_users": len(bio_obj["even_user_ids"]),
        "bioident_templates": len(bio_obj["templates"]),
        "touchalytics_even_users": len(ta_obj["even_user_ids"]),
        "touchalytics_templates": len(ta_obj["templates"]),
        "tap_priors": tap_priors,
    }
    if size_bytes > 2 * 1024 * 1024:
        raise RuntimeError(f"Template bank exceeds 2 MB budget: {size_bytes} bytes")
    return summary


if __name__ == "__main__":
    info = build_templates()
    print(json.dumps(info, indent=2))

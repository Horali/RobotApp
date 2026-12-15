"""Offline auditor for live NSF2 attempts: data/nichebench/* artifacts + the search ledger.

Reads only local files. Never touches adb, the network or secrets, and never prints raw
frames, captions or queries (creators are shown as short hashes).

Rules (conservative, fail closed):
- Every run dir and every ledger reservation is listed in time order per app. Missing or
  corrupt reports, orphaned reservations and unrecognized entries are never hidden.
- Only live vtubers build-probe seed runs can count. Feed-only, diagnostic (non-build or
  search-stream) and simulated runs are listed but never counted.
- A credited video counts only when a playback proof row backs it: verified, stable identity,
  three distinct local crop hashes that match the saved crop files, and a niche re-check.
- The latest THREE seed attempts per app form the window. A failed, unproven or missing
  attempt stays in the window. The bucket floor is the minimum over every search bucket;
  averages never compensate. Orphaned reservations in the window count as zero-yield buckets.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.nsf2_metrics import score  # noqa: E402

WIB = timezone(timedelta(hours=7))
WINDOW = 3
MIN_SEED_IDS = 3
MIN_CREATORS = 2
FLOOR_TARGET = 10
APPS = ("instagram", "tiktok", "youtube")
ALIASES = {"ig": "instagram", "tt": "tiktok", "yt": "youtube", **{a: a for a in APPS}}
RUN_NAME = re.compile(r"^(\d{8}-\d{6}-\d{6})-(instagram|tiktok|youtube)-(.+)$")
STAGES = {"start", "middle", "end"}
# Problems that make an attempt's artifacts untrustworthy: its floor drops to zero.
INTEGRITY = {
    "missing_report", "corrupt_report", "missing_evidence", "corrupt_evidence", "app_mismatch",
    "metrics_mismatch", "invalid_metric_events", "unbacked_credit", "duplicate_crop_evidence",
    "reservation_not_in_ledger", "unreserved_search", "search_count_mismatch", "ledger_unavailable",
    "feed_niche_mismatch", "proof_tools_unavailable",
}


def _load(path: Path) -> tuple[Any, str]:
    try:
        return json.loads(path.read_text(encoding="utf-8")), "ok"
    except FileNotFoundError:
        return None, "missing"
    except (OSError, ValueError):
        return None, "corrupt"


def _canon() -> tuple | None:
    """Existing production analysis: crop hash, niche test, strict handle. None when unavailable."""
    try:
        from PIL import Image
        from robotapp.warmup.creators import is_niche
        from robotapp.warmup.playback_proof import analyze_crop_image
        from robotapp.warmup.seed_steer import norm_handle_strict
    except Exception:  # noqa: BLE001 - fail closed: nothing can be backed without the canon
        return None
    return Image, analyze_crop_image, is_niche, norm_handle_strict


def read_ledger(path: Path) -> tuple[list[dict], str, int]:
    """Return (entries, status, bad_entries). Entries keep file order; repeats are kept."""
    data, status = _load(path)
    if status != "ok":
        return [], status, 0
    raw = data.get("entries") if isinstance(data, dict) else data
    if not isinstance(raw, list):
        return [], "corrupt", 0
    rows, bad = [], 0
    for entry in raw:
        app = ALIASES.get(str(entry.get("app") or "").strip().lower()) if isinstance(entry, dict) else None
        if app is None:
            bad += 1
            continue
        ts = str(entry.get("ts") or "")
        try:
            dt = datetime.fromisoformat(ts)
            dt = dt.replace(tzinfo=WIB) if dt.tzinfo is None else dt.astimezone(WIB)
        except ValueError:
            dt = None
        rows.append({"app": app, "ts": ts, "dt": dt, "mode": entry.get("mode"), "ok": entry.get("ok"),
                     "key": (app, ts, str(entry.get("query") or "").strip().casefold())})
    return rows, ("partial" if bad else "ok"), bad


def _crop_hash(run_dir: Path, frame: Any, canon: tuple) -> str | None:
    image_mod, analyze, _, _ = canon
    rel = frame.get("crop_path") if isinstance(frame, dict) else None
    if not isinstance(rel, str) or not rel or Path(rel).is_absolute() or ".." in Path(rel).parts:
        return None
    path = run_dir / rel
    try:
        if path.is_symlink() or not path.is_file() or run_dir.resolve() not in path.resolve().parents:
            return None
        with image_mod.open(path) as img:
            return analyze(img, stage="audit", ts=0.0).sha256
    except Exception:  # noqa: BLE001 - undecodable crop is unbacked
        return None


def _backed_proof(row: dict, run_dir: Path, canon: tuple) -> dict | None:
    """Return {creator, hashes} when one playback_proof row is fully backed, else None."""
    _, _, is_niche, norm_handle = canon
    ident, frames, pairs = row.get("start_identity"), row.get("frames"), row.get("pairs")
    vid = row.get("video_id")
    if row.get("verified") is not True or row.get("reason") != "verified_motion_and_identity":
        return None
    if not isinstance(vid, str) or not vid or not isinstance(ident, list) or len(ident) != 2:
        return None
    if not all(isinstance(x, str) and x for x in ident):
        return None
    if row.get("identity_stable") is not True or not ident == row.get("middle_identity") == row.get("end_identity"):
        return None
    if not isinstance(pairs, list) or len(pairs) != 2 or not all(isinstance(p, dict) and p.get("passed") is True for p in pairs):
        return None
    if not isinstance(frames, list) or len(frames) != 3 or {f.get("stage") for f in frames if isinstance(f, dict)} != STAGES:
        return None
    if row.get("niche_hit") is not True or not is_niche(" ".join(ident), "vtubers"):
        return None
    hashes = [_crop_hash(run_dir, f, canon) for f in frames]
    if None in hashes or hashes != [f.get("sha256") for f in frames] or len(set(hashes)) != 3:
        return None
    return {"creator": norm_handle(ident[0]), "hashes": hashes}


def _sig(metrics: Any) -> tuple | None:
    if not isinstance(metrics, dict) or not isinstance(metrics.get("per_search_buckets"), list):
        return None
    try:
        return (metrics.get("searches"), metrics.get("niche_watches"), metrics.get("niche_watch_share_ge_90"),
                tuple(b["niche_watches"] for b in metrics["per_search_buckets"]))
    except (KeyError, TypeError):
        return None


def _classify(rep: dict | None, ev: dict | None) -> tuple[str, str]:
    case = (rep.get("cases") or [{}])[0] if rep and isinstance(rep.get("cases"), list) and rep["cases"] else {}
    case = case if isinstance(case, dict) else {}
    if rep is not None:
        if rep.get("mode") != "live" or rep.get("simulated") is True:
            return "simulated", "not a live report"
        if rep.get("feed_only") is True or case.get("kind") == "feed":
            return "feed_only", "no search"
        if rep.get("vtubers_build_probe") is not True:
            return "diagnostic", "not a vtubers build probe"
        if case.get("kind") == "search_stream":
            return "diagnostic", "search-stream run"
        return "seed", ""
    if ev is not None:
        if ev.get("simulated") is True:
            return "simulated", "not a live report"
        if ev.get("feed_only") is True:
            return "feed_only", "no search"
        if ev.get("vtubers_build_probe") is False:
            return "diagnostic", "not a vtubers build probe"
    return "seed", "unknown kind, counted as failed"


def _organic(rep: dict | None, start: datetime) -> tuple[dict | None, bool]:
    """Return (organic sample or None, mismatch flag)."""
    fn = rep.get("feed_niche") if rep else None
    if not isinstance(fn, dict):
        return None, False
    hits, total = fn.get("hits"), fn.get("total")
    ok = all(isinstance(v, int) and not isinstance(v, bool) for v in (hits, total)) and 0 <= hits <= total
    case = (rep.get("cases") or [{}])[0] if isinstance(rep.get("cases"), list) and rep["cases"] else {}
    mismatch = bool(ok and isinstance(case, dict) and "feed_total" in case
                    and (case.get("feed_hits"), case.get("feed_total")) != (hits, total))
    if not ok or total == 0:
        return None, mismatch
    return {"hits": hits, "total": total, "date": fn.get("observed_wib_date") or start.strftime("%Y-%m-%d"),
            "date_source": "report" if fn.get("observed_wib_date") else "run_dir",
            "source": fn.get("source") or "probe_feed_sample"}, mismatch


def audit_attempt(run_dir: Path, app: str, label: str, start: datetime, ledger: Counter,
                  ledger_status: str, canon: tuple | None) -> tuple[dict, dict]:
    """Audit one run dir. Returns (record, {video_id: crop hashes}). Mutates ``ledger`` (matched keys)."""
    rep, rep_st = _load(run_dir / "report.json")
    ev, ev_st = _load(run_dir / "playback_evidence.json")
    evs, evs_st = _load(run_dir / "events.json")
    rep = rep if isinstance(rep, dict) else None
    ev = ev if isinstance(ev, dict) else None
    evs = evs if isinstance(evs, list) else None
    problems: list[str] = []
    if rep is None:
        problems.append("missing_report" if rep_st == "missing" else "corrupt_report")
    kind, kind_reason = _classify(rep, ev)
    case = rep["cases"][0] if rep and isinstance(rep.get("cases"), list) and rep["cases"] and isinstance(rep["cases"][0], dict) else {}
    if (ev and ev.get("app") not in (None, app)) or (case.get("app") not in (None, app)):
        problems.append("app_mismatch")
    needs_ev = kind in ("seed", "feed_only") or bool(rep and rep.get("vtubers_build_probe") is True)
    audited = claimed = None
    seed_ids: set[str] = set()
    creators: set[str] = set()
    hashes_by_id: dict[str, list[str]] = {}
    if ev is None:
        if needs_ev:
            problems.append("missing_evidence" if ev_st == "missing" else "corrupt_evidence")
    elif not isinstance(ev.get("metric_events"), list) or not isinstance(ev.get("evidence"), list):
        problems.append("corrupt_evidence")
    else:
        events, rows = ev["metric_events"], [r for r in ev["evidence"] if isinstance(r, dict)]
        try:
            claimed = score(events)
            stored = [ev.get("nsf2_metrics")] + ([rep.get("nsf2_metrics")] if rep else [])
            if any(_sig(m) != _sig(claimed) for m in stored):
                problems.append("metrics_mismatch")
            backed: dict[str, dict] = {}
            if canon is None:
                problems.append("proof_tools_unavailable")
            else:
                for row in rows:
                    if row.get("t") == "playback_proof" and row.get("video_id") not in backed:
                        proof = _backed_proof(row, run_dir, canon)
                        if proof:
                            backed[row["video_id"]] = proof
            # Unbacked watches keep their seconds as non-niche dwell, so they cannot raise the share.
            audited = score([dict(e, is_niche=False) if e.get("kind") == "watch" and e.get("video_id")
                             and e.get("video_id") not in backed else e for e in events])
            credited = {v for b in audited["per_search_buckets"] for v in b["video_ids"]}
            if audited["niche_watches"] != claimed["niche_watches"]:
                problems.append("unbacked_credit")
            seed_ids = {e.get("video_id") for e in events if e.get("kind") == "watch" and e.get("phase") == "seed"} & credited
            creators = {backed[v]["creator"] for v in seed_ids}
            hashes_by_id = {v: backed[v]["hashes"] for v in credited}
        except (ValueError, TypeError, KeyError, AttributeError):
            problems.append("invalid_metric_events")
        reserved = [r for r in rows if r.get("t") == "search_reserved"]
        recorded = [r for r in rows if r.get("t") == "search_recorded"]
        for r in reserved:
            key = (app, str(r.get("ts") or ""), str(r.get("query") or "").strip().casefold())
            if ledger_status not in ("ok", "partial"):
                problems.append("ledger_unavailable")
            elif ledger[key] > 0:
                ledger[key] -= 1
            else:
                problems.append("reservation_not_in_ledger")
        if recorded:
            problems.append("unreserved_search")
        if audited is not None and audited["searches"] != len(reserved) + len(recorded):
            problems.append("search_count_mismatch")
        if kind == "feed_only" and audited and audited["searches"]:
            problems.append("search_in_feed_only")
    organic, organic_bad = _organic(rep, start)
    if organic_bad:
        problems.append("feed_niche_mismatch")

    stop_reasons = [e.get("reason") for e in evs or [] if isinstance(e, dict) and e.get("t") == "probe_stopped"]
    cleanup = sum(1 for e in evs or [] if isinstance(e, dict) and e.get("t") == "cleanup_error")
    drop_events = sum(1 for e in evs or [] if isinstance(e, dict) and e.get("t") == "vpn_dropped")
    rep_drops = rep.get("vpn_drops") if rep else None
    drops = max(drop_events, rep_drops) if isinstance(rep_drops, int) and not isinstance(rep_drops, bool) else (
        drop_events if evs is not None else None)
    if kind == "seed":
        if rep is not None and rep.get("seed_ok") is not True:
            problems.append("report_seed_failed")
        if audited is not None and not audited["searches"]:
            problems.append("no_search")
        elif len(seed_ids) < MIN_SEED_IDS:
            problems.append("fewer_than_3_seed_ids")
        if evs is None:
            problems.append("events_unavailable")
        if stop_reasons:
            problems.append("stopped")
        if cleanup:
            problems.append("cleanup_error")
    buckets = [b["niche_watches"] for b in audited["per_search_buckets"]] if audited else []
    problems = list(dict.fromkeys(problems))
    record = {
        "type": "attempt", "name": run_dir.name, "app": app, "label": label, "ts": start.isoformat(),
        "kind": kind, "kind_reason": kind_reason, "problems": problems,
        "report": rep_st if rep is None else "ok", "evidence": ev_st if ev is None else "ok",
        "seed_ok_reported": rep.get("seed_ok") if rep else None,
        "searches": audited["searches"] if audited else None, "bucket_niche_watches": buckets,
        "avg_per_search": audited["niche_watches_per_search"] if audited else None,
        "claimed_niche_watches": claimed["niche_watches"] if claimed else None,
        "credited_niche_watches": audited["niche_watches"] if audited else None,
        "duplicate_watches_ignored": audited["duplicate_watches_ignored"] if audited else None,
        "seed_ids": len(seed_ids), "creators": len(creators),
        "creator_ids": sorted(hashlib.sha256(c.encode()).hexdigest()[:8] for c in creators),
        "niche_watch_share": audited["niche_watch_share"] if audited else None,
        "niche_watch_share_ge_90": bool(audited["niche_watch_share_ge_90"]) if audited else None,
        "niche_watch_s": audited["niche_watch_s"] if audited else None,
        "all_watch_s": audited["all_watch_s"] if audited else None,
        "vpn_drops": drops, "cleanup_errors": cleanup if evs is not None else None,
        "stop_reason": (stop_reasons[-1] if stop_reasons else None) if evs is not None else "unavailable",
        "organic_sample": organic,
    }
    return record, hashes_by_id


def _finalize(rec: dict) -> None:
    """Set eligibility and the conservative per-attempt floor after all problems are known."""
    rec["eligible"] = rec["kind"] == "seed" and not rec["problems"]
    if rec["kind"] != "seed":
        rec["bucket_floor"] = None
    elif INTEGRITY & set(rec["problems"]) or not rec["bucket_niche_watches"]:
        rec["bucket_floor"] = 0
    else:
        rec["bucket_floor"] = min(rec["bucket_niche_watches"])


def audit(root: Path, ledger_path: Path, apps: tuple[str, ...] = APPS) -> dict:
    entries, ledger_status, bad = read_ledger(ledger_path)
    pool = Counter(e["key"] for e in entries)
    canon = _canon()
    unparsed: list[str] = []
    runs: dict[str, list] = {a: [] for a in APPS}
    for path in sorted(root.iterdir()) if root.is_dir() else []:
        m = RUN_NAME.match(path.name) if path.is_dir() and not path.is_symlink() else None
        try:
            start = datetime.strptime(m.group(1), "%Y%m%d-%H%M%S-%f").replace(tzinfo=WIB) if m else None
        except ValueError:
            start = None
        if start is None:
            unparsed.append(path.name)
        else:
            runs[m.group(2)].append((start, path, m.group(3)))
    out_apps: dict[str, dict] = {}
    for app in apps:
        attempts, owners = [], {}
        for start, path, label in sorted(runs[app], key=lambda r: (r[0], r[1].name)):
            rec, hashes = audit_attempt(path, app, label, start, pool, ledger_status, canon)
            attempts.append(rec)
            for vid, hs in hashes.items():
                for h in hs:
                    owners.setdefault(h, set()).add((rec["name"], vid))
        shared = {o for group in owners.values() if len(group) > 1 for o in group}
        for rec in attempts:
            if any(o[0] == rec["name"] for o in shared):
                rec["problems"].append("duplicate_crop_evidence")
            _finalize(rec)
        left, orphans = Counter(pool), []
        for e in entries:
            if e["app"] == app and left[e["key"]] > 0:
                left[e["key"]] -= 1
                orphans.append(e)
        window = [r for r in attempts if r["kind"] == "seed"][-WINDOW:]
        w_start = datetime.fromisoformat(window[0]["ts"]) if window else None
        rows = list(attempts)
        in_window = 0
        for e in orphans:
            hit = bool(window) and (e["dt"] is None or e["dt"] >= w_start)
            in_window += hit
            rows.append({"type": "orphan_reservation", "ts": e["dt"].isoformat() if e["dt"] else e["ts"] or None,
                         "mode": e["mode"], "ok": e["ok"], "in_window": hit})
        rows.sort(key=lambda r: _when(r["ts"]))
        eligible = [r for r in window if r["eligible"]]
        creators = {c for r in eligible for c in r["creator_ids"]}
        floors = [r["bucket_floor"] for r in window] + [0] * in_window
        floor = min(floors) if window else None
        share = all(r["niche_watch_share_ge_90"] is True for r in window) if window else None
        blockers = []
        if len(window) < WINDOW or len(eligible) < WINDOW:
            blockers.append(f"only {len(eligible)}/{WINDOW} eligible consecutive seed runs")
        if len(creators) < MIN_CREATORS:
            blockers.append(f"{len(creators)} distinct verified creators (<{MIN_CREATORS})")
        if floor is None or floor < FLOOR_TARGET:
            blockers.append("bucket floor " + ("unavailable" if floor is None else f"{floor} (<{FLOOR_TARGET})"))
        if share is not True:
            blockers.append("niche watch share >=90% " + ("unavailable" if share is None else "not met"))
        if in_window:
            blockers.append(f"{in_window} orphaned search reservation(s) in window")
        if ledger_status != "ok":
            blockers.append(f"ledger {ledger_status}")
        out_apps[app] = {
            "app": app, "attempts": len(attempts), "seed_attempts": len([r for r in attempts if r["kind"] == "seed"]),
            "window": [r["name"] for r in window], "eligible_in_window": len(eligible),
            "creators": len(creators) if window else None, "bucket_floor": floor,
            "niche_watch_share_ge_90_all": share, "orphans": len(orphans), "orphans_in_window": in_window,
            "confirmed": not blockers, "blockers": blockers, "timeline": rows,
        }
    return {"root": str(root), "ledger": {"path": str(ledger_path), "status": ledger_status, "entries": len(entries),
                                           "bad_entries": bad},
            "unparsed": unparsed, "apps": out_apps, "all_confirmed": all(a["confirmed"] for a in out_apps.values())}


def _when(value: Any) -> datetime:
    """Sort key: unparsable or missing times go last, never dropped."""
    try:
        return datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return datetime.max.replace(tzinfo=WIB)


def _f(value: Any) -> str:
    return "unavailable" if value is None else str(value)


def format_report(rep: dict) -> str:
    led = rep["ledger"]
    lines = [f"nsf2 evidence | root {rep['root']} | ledger {led['status']} ({led['entries']} entries, "
             f"{led['bad_entries']} bad) | unparsed {len(rep['unparsed'])}"]
    lines += [f"  unparsed: {name}" for name in rep["unparsed"]]
    for app, a in rep["apps"].items():
        lines.append(f"{app}: confirmed={'YES' if a['confirmed'] else 'NO'} | eligible {a['eligible_in_window']}/{WINDOW}"
                     f" of last {len(a['window'])} seed | creators {_f(a['creators'])} | bucket floor {_f(a['bucket_floor'])}"
                     f" | share>=90 {_f(a['niche_watch_share_ge_90_all'])} | orphans {a['orphans']}"
                     f" ({a['orphans_in_window']} in window) | attempts {a['attempts']}")
        if a["blockers"]:
            lines.append("  blockers: " + "; ".join(a["blockers"]))
        for r in a["timeline"]:
            when = (r["ts"] or "unknown time")[:19]
            if r["type"] == "orphan_reservation":
                lines.append(f"  {when} ORPHAN search reservation ok={r['ok']} mode={r['mode']} in_window={r['in_window']}")
                continue
            tag = "ELIGIBLE" if r["eligible"] else ("FAILED" if r["kind"] == "seed" else "not counted")
            org = r["organic_sample"]
            organic = f"{org['hits']}/{org['total']} {org['date']}" if org else "unavailable"
            lines.append(
                f"  {when} {r['kind']} {r['label']} {tag} | searches {_f(r['searches'])} buckets {r['bucket_niche_watches']}"
                f" floor {_f(r['bucket_floor'])} avg {_f(r['avg_per_search'])} | seed ids {r['seed_ids']} creators {r['creators']}"
                f" | share>=90 {_f(r['niche_watch_share_ge_90'])} | drops {_f(r['vpn_drops'])} cleanup {_f(r['cleanup_errors'])}"
                f" stop {_f(r['stop_reason'])} | organic {organic}"
                + (f" | {r['kind_reason']}" if r["kind_reason"] else "")
                + (f" | problems: {','.join(r['problems'])}" if r["problems"] else ""))
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Audit live NSF2 attempts and per-search evidence (offline).")
    p.add_argument("--root", type=Path, default=ROOT / "data" / "nichebench", help="live run directory")
    p.add_argument("--ledger", type=Path, default=ROOT / "data" / "sst-tmp" / "live_search_ledger.json")
    p.add_argument("--app", choices=sorted(ALIASES), help="audit one app only (ig/tt/yt or full name)")
    p.add_argument("--json", action="store_true", help="print the full report as JSON")
    p.add_argument("--strict", action="store_true", help="exit 1 unless every audited app is confirmed")
    args = p.parse_args(argv)
    report = audit(args.root, args.ledger, (ALIASES[args.app],) if args.app else APPS)
    print(json.dumps(report, indent=2) if args.json else format_report(report))
    return int(args.strict and not report["all_confirmed"])


if __name__ == "__main__":
    raise SystemExit(main())

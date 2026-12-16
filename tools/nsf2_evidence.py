"""Offline auditor for live NSF2 attempts: data/nichebench/* artifacts + the search ledger.

Reads only local files. Never touches adb, the network or secrets, and never prints raw
frames, captions or queries (creators are shown as short hashes).

Rules (conservative, fail closed):
- Every run dir and every ledger reservation is listed in time order per app. Missing or
  corrupt reports, orphaned reservations and unrecognized entries are never hidden.
- Only live vtubers build-probe seed runs can count. Feed-only, diagnostic (non-build or
  search-stream) and simulated runs are listed but never counted.
- A credited video counts only when a playback proof row backs it: verified, stable identity,
  three distinct local crop hashes that match the saved crop files (production names only, never
  a path that leaves the run dir), non-blank crops, a niche re-check and a seed creator that the
  run itself opened from the real seed allowlist.
- An attempt is eligible only with zero VPN drops, zero cleanup errors, a reservation in the ledger
  for every search (same app, same query, inside the run time span) and at least 10 backed
  distinct watches in EVERY search bucket.
- Historical attempts are never dropped. Wasted searches over all attempts are reported
  separately from the success of the latest window.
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
from fractions import Fraction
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
    "feed_niche_mismatch", "proof_tools_unavailable", "reservation_mismatch", "reservation_out_of_run",
}
CROP_REL = re.compile(r"playback_crops/watch-\d{3,}-(start|middle|end)\.png")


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
        from robotapp.warmup.niche_image import is_vtuber_character_tag
        from robotapp.warmup.nichebench import _allowed_seed_handles
        from robotapp.warmup.playback_proof import analyze_crop_image
        from robotapp.warmup.seed_steer import norm_handle_strict, strip_bidi
    except Exception:  # noqa: BLE001 - fail closed: nothing can be backed without the canon
        return None
    return (
        Image,
        analyze_crop_image,
        is_niche,
        norm_handle_strict,
        _allowed_seed_handles,
        strip_bidi,
        is_vtuber_character_tag,
    )


def _instant(ts: Any) -> datetime | None:
    try:
        dt = datetime.fromisoformat(str(ts))
    except ValueError:
        return None
    return dt.replace(tzinfo=WIB) if dt.tzinfo is None else dt.astimezone(WIB)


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
        dt = _instant(ts)
        rows.append({"app": app, "ts": ts, "dt": dt, "mode": entry.get("mode"), "ok": entry.get("ok"),
                     "key": (app, dt.isoformat() if dt else "bad:" + ts, str(entry.get("query") or "").strip().casefold())})
    return rows, ("partial" if bad else "ok"), bad


def _crop_hash(run_dir: Path, frame: Any, canon: tuple) -> str | None:
    """Hash of one saved crop. Only the exact production name is read: no traversal, drive or link."""
    rel = frame.get("crop_path") if isinstance(frame, dict) else None
    if not isinstance(rel, str) or not CROP_REL.fullmatch(rel) or not rel.endswith(f"-{frame.get('stage')}.png"):
        return None
    path = run_dir / rel
    try:
        if path.is_symlink() or path.parent.is_symlink() or not path.is_file() or run_dir.resolve() not in path.resolve().parents:
            return None
        with canon[0].open(path) as img:
            seen = canon[1](img, stage="audit", ts=0.0)
        return seen.sha256 if seen.non_blank else None
    except Exception:  # noqa: BLE001 - undecodable crop is unbacked
        return None


def _valid_image_reason(raw: Any, is_vtuber_tag: Any) -> bool:
    """True only for threshold-passing (>=0.50) allowlisted VTuber image_reason strings."""
    if not isinstance(raw, str):
        return False
    m = re.fullmatch(r"image:([a-z0-9_.'!()+/-]+):(0\.[5-9]\d|1\.00)", raw.strip())
    if not m:
        return False
    tag = m.group(1)
    if tag in {"virtual_youtuber", "hololive_idol_uniform"}:
        return True
    return callable(is_vtuber_tag) and bool(is_vtuber_tag(tag))


def _proof_niche_inputs(row: dict, ident: list[str]) -> tuple[str, str, str]:
    """Collect verified identity text, creator handle, and optional structured signals from a proof row."""
    parts: list[str] = [ident[0], ident[1]]
    sig = row.get("niche_signals") if isinstance(row.get("niche_signals"), dict) else {}
    sources = (sig, row)
    for key in ("display_name", "audio", "search_topic"):
        for src in sources:
            val = src.get(key)
            if isinstance(val, str) and val.strip():
                parts.append(val.strip())
    for key in ("handles", "extra"):
        for src in sources:
            vals = src.get(key)
            if isinstance(vals, list):
                for item in vals:
                    if isinstance(item, str) and item.strip():
                        parts.append(item.strip())
    ocr_parts: list[str] = []
    for src in sources:
        val = src.get("ocr_text")
        if isinstance(val, str) and val.strip():
            ocr_parts.append(val.strip())
    deduped = list(dict.fromkeys(parts))
    ocr_text = " ".join(dict.fromkeys(ocr_parts))
    return " ".join(deduped), ident[0], ocr_text


def _backed_proof(row: dict, run_dir: Path, canon: tuple, app: str) -> dict | None:
    """Return {creator, hashes, spent} when one playback_proof row is fully backed, else None."""
    _, _, is_niche, norm_handle, _, strip_bidi = canon[:6]
    is_vtuber_tag = canon[6] if len(canon) > 6 else None
    spent = row.get("spent_s")
    ident, frames, pairs = row.get("start_identity"), row.get("frames"), row.get("pairs")
    vid = row.get("video_id")
    if row.get("verified") is not True or row.get("reason") != "verified_motion_and_identity":
        return None
    if row.get("app") != app or isinstance(spent, bool) or not isinstance(spent, (int, float)) or not spent > 0:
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
    niche_text, creator_handle, ocr_text = _proof_niche_inputs(row, ident)
    text_backed = bool(
        is_niche(niche_text, "vtubers", creator_handle=creator_handle, ocr_text=ocr_text)
    )
    image_backed = _valid_image_reason(row.get("image_reason"), is_vtuber_tag)
    if row.get("niche_hit") is not True or not (text_backed or image_backed):
        return None
    hashes = [_crop_hash(run_dir, f, canon) for f in frames]
    if None in hashes or hashes != [f.get("sha256") for f in frames] or len(set(hashes)) != 3:
        return None
    return {"creator": norm_handle(ident[0]), "raw_author_cf": strip_bidi(ident[0]).casefold(),
            "hashes": hashes, "spent": float(spent),
            "text_backed": text_backed, "image_backed": image_backed}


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


def _exact_share_ge_90(events: list[dict]) -> bool:
    """Niche dwell >= 90% of all dwell in exact decimal arithmetic (same dedupe rules as ``score``)."""
    dwell: dict[str, list] = {}
    extra = Fraction(0)
    for e in events:
        secs = Fraction(repr(float(e["seconds"]))) if e.get("kind") == "watch" else Fraction(0)
        if secs == 0 or e.get("verified_playback") is not True or e.get("eligible") is not True:
            continue
        vid = str(e.get("video_id") or "").strip()
        if not vid:
            extra += secs
            continue
        slot = dwell.setdefault(vid, [secs, True])
        slot[0], slot[1] = max(slot[0], secs), slot[1] and e.get("is_niche") is True
    total = sum(s for s, _ in dwell.values()) + extra
    return total > 0 and sum(s for s, n in dwell.values() if n) * 10 >= total * 9


def _opened_handles(evs: list | None, app: str, canon: tuple) -> set[str]:
    """Seed handles this run really opened: ok profile event, no wrong profile, on the real allowlist."""
    allowed, norm, out = canon[4](app), canon[3], set()
    for e in evs or []:
        if (isinstance(e, dict) and e.get("t") == "seed_profile" and e.get("ok") is True
                and not e.get("wrong_profile") and e.get("app") in (None, "", app)):
            got = norm(str(e.get("actual") or ""))
            if got and got == norm(str(e.get("expected") or "")) and got in allowed:
                out.add(got)
    return out


def _opened_profiles(evs: list | None, app: str, canon: tuple) -> tuple[set[str], dict[str, str]]:
    """Verified opened handles plus display-name aliases mapped to them, fail closed on ambiguity."""
    allowed, norm, strip_bidi = canon[4](app), canon[3], canon[5]
    opened: set[str] = set()
    claims: dict[str, set[str]] = {}
    for e in evs or []:
        if not (isinstance(e, dict) and e.get("t") == "seed_profile" and e.get("ok") is True
                and not e.get("wrong_profile") and e.get("app") in (None, "", app)):
            continue
        got = norm(str(e.get("actual") or ""))
        if not got or got != norm(str(e.get("expected") or "")) or got not in allowed:
            continue
        opened.add(got)
        raw_dname = e.get("display_name")
        if not isinstance(raw_dname, str) or not strip_bidi(raw_dname).strip():
            continue
        keys = {norm(raw_dname), strip_bidi(raw_dname).strip().casefold()}
        for key in keys:
            if key:
                claims.setdefault(key, set()).add(got)
    alias_to_handle = {key: next(iter(handles)) for key, handles in claims.items() if len(handles) == 1}
    return opened, alias_to_handle


def audit_attempt(run_dir: Path, app: str, label: str, start: datetime, ledger: Counter,
                  ledger_status: str, canon: tuple | None, end: datetime | None = None) -> tuple[dict, dict]:
    """Audit one run dir. Returns (record, {video_id: crop hashes}). Mutates ``ledger`` (matched keys).

    ``end`` is the start of the next run of the same app: a reservation must fall in [start, end)."""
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
    exact_ge_90 = False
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
        if len(rows) != len(ev["evidence"]):
            problems.append("corrupt_evidence")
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
                    if row.get("t") == "playback_proof":
                        proof = _backed_proof(row, run_dir, canon, app)
                        if proof and (row["video_id"] not in backed or proof["spent"] > backed[row["video_id"]]["spent"]):
                            backed[row["video_id"]] = proof
            opened = _opened_handles(evs, app, canon) if canon else set()
            _, alias_to_handle = _opened_profiles(evs, app, canon) if canon else (set(), {})

            def creator_handle(p: dict) -> str | None:
                if p["creator"] in opened:
                    return p["creator"]
                return alias_to_handle.get(p["creator"]) or alias_to_handle.get(p.get("raw_author_cf", ""))

            def real(e: dict) -> bool:
                """Backed by proof, no longer than the proof watched, and a seed watch of an opened seed creator."""
                p = backed.get(e.get("video_id"))
                if not p or e["seconds"] > p["spent"] + 0.01:
                    return False
                phase = e.get("phase")
                if phase == "seed":
                    return bool(p.get("text_backed")) and creator_handle(p) is not None
                if phase == "search_stream" and kind != "seed":
                    return bool(p.get("text_backed") or p.get("image_backed"))
                return bool(p.get("text_backed"))

            # Unbacked watches keep their seconds as non-niche dwell, so they cannot raise the share.
            events_a = [dict(e, is_niche=False) if e.get("kind") == "watch" and e.get("video_id") and not real(e) else e
                        for e in events]
            audited = score(events_a)
            exact_ge_90 = _exact_share_ge_90(events_a)
            credited = {v for b in audited["per_search_buckets"] for v in b["video_ids"]}
            if audited["niche_watches"] != claimed["niche_watches"]:
                problems.append("unbacked_credit")
            seed_ids = {
                e.get("video_id") for e in events
                if e.get("kind") == "watch" and e.get("phase") == "seed"
                and e.get("verified_playback") is True and e.get("eligible") is True
                and e.get("full_watch") is True and e.get("is_niche") is True and real(e)
            } & credited
            creators = {creator_handle(backed[v]) for v in seed_ids} - {None}
            hashes_by_id = {v: backed[v]["hashes"] for v in credited}
        except (ValueError, TypeError, KeyError, AttributeError):
            problems.append("invalid_metric_events")
        reserved = [r for r in rows if r.get("t") == "search_reserved"]
        recorded = [r for r in rows if r.get("t") == "search_recorded"]
        for r in reserved:
            at = _instant(r.get("ts"))
            key = (app, at.isoformat() if at else "bad:" + str(r.get("ts")), str(r.get("query") or "").strip().casefold())
            if ledger_status not in ("ok", "partial"):
                problems.append("ledger_unavailable")
            elif ALIASES.get(str(r.get("app") or "").strip().lower()) != app:
                problems.append("reservation_mismatch")
            elif at is None or at < start or (end is not None and at >= end):
                problems.append("reservation_out_of_run")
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
    rep_ok = isinstance(rep_drops, int) and not isinstance(rep_drops, bool) and rep_drops >= 0
    case_drops = case.get("vpn_drops")
    case_drops_ok = isinstance(case_drops, int) and not isinstance(case_drops, bool) and case_drops >= 0
    drops = max(drop_events, rep_drops) if rep_ok else (drop_events if evs is not None else None)
    if case_drops_ok and drops is not None:
        drops = max(drops, case_drops)
    buckets = [b["niche_watches"] for b in audited["per_search_buckets"]] if audited else []
    if kind == "seed":
        if rep is not None and (rep.get("seed_ok") is not True or case.get("passed") is False):
            problems.append("report_seed_failed")
        if audited is not None and not audited["searches"]:
            problems.append("no_search")
        elif len(seed_ids) < MIN_SEED_IDS:
            problems.append("fewer_than_3_seed_ids")
        if buckets and min(buckets) < FLOOR_TARGET:
            problems.append(f"bucket_below_{FLOOR_TARGET}")
        if evs is None:
            problems.append("events_unavailable")
        elif not evs:
            problems.append("empty_events")
        if stop_reasons:
            problems.append("stopped")
        if cleanup or "cleanup error" in str(case.get("reason") or "").lower():
            problems.append("cleanup_error")
        if not rep_ok:
            problems.append("vpn_drops_unavailable")
        if drops:
            problems.append("vpn_dropped")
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
        "niche_watch_share_ge_90": exact_ge_90 if audited else None, "wasted_searches": None,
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
    searches = rec["searches"]
    # Wasted = searches that did not buy a trusted bucket of >= 10 backed watches (all of them on an integrity failure).
    rec["wasted_searches"] = None if rec["kind"] != "seed" or searches is None else (
        searches if INTEGRITY & set(rec["problems"]) else sum(b < FLOOR_TARGET for b in rec["bucket_niche_watches"]))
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
        ordered = sorted(runs[app], key=lambda r: (r[0], r[1].name))
        for i, (start, path, label) in enumerate(ordered):
            end = ordered[i + 1][0] if i + 1 < len(ordered) else None
            rec, hashes = audit_attempt(path, app, label, start, pool, ledger_status, canon, end)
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
        seeds = [r for r in attempts if r["kind"] == "seed"]
        known = [r["searches"] for r in seeds if r["searches"] is not None]
        drops = [r["vpn_drops"] for r in window]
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
            # Absolute, never erased: every search any attempt or stray reservation spent, and how many bought nothing.
            "searches_all_attempts": sum(known) + len(orphans),
            "wasted_searches_all": sum(r["wasted_searches"] or 0 for r in seeds) + len(orphans),
            "wasted_searches_window": sum(r["wasted_searches"] or 0 for r in window) + in_window,
            "wasted_unknown_attempts": sum(r["wasted_searches"] is None for r in seeds),
            "vpn_drops_window": None if not window or None in drops else sum(drops),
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
                     f" ({a['orphans_in_window']} in window) | attempts {a['attempts']}"
                     f" | wasted searches all {a['wasted_searches_all']}/{a['searches_all_attempts']}"
                     f" window {a['wasted_searches_window']} | window drops {_f(a['vpn_drops_window'])}")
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

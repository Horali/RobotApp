"""Replay new worktree captures (data/nichebench) alongside the historical NSF2 roots.

This wraps ``nsf2_replay.run_nsf2_offline`` (it does not change it). The historical
roots replay as before. The local root adds three things:

* every complete local capture goes through the real ``replay_probe_capture`` API;
* feed-only, incomplete, empty and unknown folders stay visible as separate
  coverage rows. They never turn into seed results, watches or motion;
* a local ``playback_evidence.json`` is linked to its row. Only rows with
  ``t == "playback_proof"`` and ``verified is True`` are noted, and nothing
  from the file is added to the replay metrics.

All IDs are deterministic. Nothing here uses adb, the network or a phone.
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
from dataclasses import asdict
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
TOOLS_DIR = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import nsf2_metrics
import nsf2_replay as nr
from robotapp.warmup.nichebench import CaseResult

DEFAULT_LOCAL_DIR = ROOT / "data" / "nichebench"
LOCAL_SOURCE = "local"
CATEGORIES = ("replayed", "feed_only", "incomplete", "empty", "unknown")
FEED_KIND = "feed"


def _path_key(path: Path) -> str:
    """Identity of a path: resolved, absolute and case-normalized."""
    return os.path.normcase(os.path.realpath(path))


def resolve_roots(
    niche_dir: Path | None,
    main_nichebench_dir: Path | None,
    s11_dir: Path | None,
    local_dir: Path | None,
    no_local: bool,
) -> dict[str, Path | None]:
    """Fill the CLI roots with defaults.

    The default local root joins the run only when no historical root was
    overridden. An explicit ``--niche-dir``, ``--main-nichebench-dir`` or
    ``--s11-dir`` means the caller picked the inputs, so the run stays hermetic.
    An explicit ``--local-dir`` always counts. ``--no-local`` always wins.
    """
    overridden = any(p is not None for p in (niche_dir, main_nichebench_dir, s11_dir))
    if no_local:
        local = None
    elif local_dir is not None:
        local = local_dir
    elif overridden:
        local = None
    else:
        local = DEFAULT_LOCAL_DIR
    return {
        "niche_dir": niche_dir if niche_dir is not None else nr.DEFAULT_NICHE_DIR,
        "main_nichebench_dir": main_nichebench_dir if main_nichebench_dir is not None else nr.DEFAULT_MAIN_NICHEBENCH_DIR,
        "s11_dir": s11_dir if s11_dir is not None else nr.DEFAULT_S11_DIR,
        "local_dir": local,
    }


def _digest(*parts: str, size: int = 10) -> str:
    h = hashlib.sha256()
    for part in parts:
        h.update(part.encode("utf-8"))
        h.update(b"\0")
    return h.hexdigest()[:size]


def local_run_id(folder: Path, app: str) -> str:
    """Deterministic ID from the folder name and its files (names and sizes), not its location."""
    listing = []
    for p in sorted(folder.rglob("*")):
        if p.is_file():
            listing.append(f"{p.relative_to(folder).as_posix()}:{p.stat().st_size}")
    return f"nsf2-local-{app}-{_digest(folder.name, *listing)}"


def read_playback_evidence(folder: Path, app: str) -> dict[str, Any]:
    """Link ``playback_evidence.json`` to a row. Count only verified playback proofs."""
    info: dict[str, Any] = {
        "present": False,
        "readable": False,
        "app_mismatch": False,
        "verified_proofs": 0,
        "unverified_ignored": 0,
        "metric_events": 0,
        "counted_in_metrics": False,
    }
    path = folder / "playback_evidence.json"
    if not path.is_file():
        return info
    info["present"] = True
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return info
    if not isinstance(payload, dict):
        return info
    info["readable"] = True
    declared = payload.get("app")
    if isinstance(declared, str) and declared and declared != app:
        info["app_mismatch"] = True
        return info
    events = payload.get("metric_events")
    info["metric_events"] = len(events) if isinstance(events, list) else 0
    rows = payload.get("evidence")
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict) or row.get("t") != "playback_proof":
            continue
        if row.get("verified") is True:
            info["verified_proofs"] += 1
        else:
            info["unverified_ignored"] += 1
    return info


def _coverage_case(name: str, app: str, kind: str, reason: str, folder: Path, extra: dict[str, Any]) -> dict[str, Any]:
    result = CaseResult(name=name, app=app, kind=kind, passed=False, reason=reason)
    result.checkpoints.update({
        "source": LOCAL_SOURCE,
        "evidence_kind": "coverage",
        "capture_dir": str(folder),
        **extra,
    })
    metrics = {
        **nsf2_metrics.score([]),
        "available": False,
        "unavailable_reason": "coverage_only_not_replayed",
    }
    return {
        **asdict(result),
        "source": LOCAL_SOURCE,
        "evidence_kind": "coverage",
        "metrics": metrics,
        "recorded": nr.unavailable_recorded_summary(),
    }


def inspect_local_capture(folder: Path) -> dict[str, Any]:
    """Classify one local folder. Read only: no replay, no writes."""
    name_app = nr.CAPTURE_DIR_RE.match(folder.name)
    named_app = name_app.group(1) if name_app else ""
    if not any(p.is_file() for p in folder.rglob("*")):
        return {"category": "empty", "app": named_app or "unknown", "reason": "no files in capture directory", "index": None}
    index = nr.index_probe_capture(folder, LOCAL_SOURCE)
    if index.app not in nr.RUNNERS:
        return {"category": "unknown", "app": "unknown", "reason": f"unknown app for directory {folder.name!r}", "index": index}
    problems: list[str] = [m for m in index.missing_evidence if m != "no_saved_ui_frames"]
    if index.frames_total == 0:
        problems.insert(0, "no saved UI frames")
    problems.extend(f"invalid dump {d}" for d in index.invalid_dumps)
    if problems:
        return {"category": "incomplete", "app": index.app, "reason": "incomplete capture: " + ", ".join(problems), "index": index}
    if index.recorded_kind == FEED_KIND:
        return {
            "category": "feed_only",
            "app": index.app,
            "reason": "feed-only capture: no seed evidence, not counted as a seed result",
            "index": index,
        }
    return {"category": "replayed", "app": index.app, "reason": "", "index": index}


def _unique_name(base: str, folder: Path, taken: set[str]) -> str:
    if base not in taken:
        return base
    parts = folder.name.split("-")
    suffix = "-".join(parts[:3]) if len(parts) >= 3 and parts[0].isdigit() else folder.name
    candidate = f"{base}@{suffix}"
    n = 2
    while candidate in taken:
        candidate = f"{base}@{suffix}#{n}"
        n += 1
    return candidate


def _replay_local_root(
    apps: list[str],
    local_dir: Path,
    historical_keys: set[str],
    taken_names: set[str],
    sample_feed: int,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
    cases: list[dict[str, Any]] = []
    rows: list[dict[str, Any]] = []
    info: dict[str, Any] = {"deduped": [], "skipped_other_app": 0, "found_dirs": 0}
    dirs = sorted((p for p in local_dir.iterdir() if p.is_dir()), key=lambda p: p.name)
    info["found_dirs"] = len(dirs)
    for d in dirs:
        if _path_key(d) in historical_keys:
            info["deduped"].append(d.name)
            continue
        verdict = inspect_local_capture(d)
        category, app, index = verdict["category"], verdict["app"], verdict["index"]
        if app != "unknown" and app not in apps:
            info["skipped_other_app"] += 1
            continue
        run_id = local_run_id(d, app)
        base_name = f"{LOCAL_SOURCE}_{app}_{index.label if index is not None else d.name}"
        name = _unique_name(base_name, d, taken_names)
        taken_names.add(name)
        evidence = read_playback_evidence(d, app)
        frames = index.frames_total if index is not None else 0
        case: dict[str, Any] | None
        if category == "replayed":
            case = nr.replay_probe_capture(d, LOCAL_SOURCE, sample_feed=sample_feed)
            case["name"] = name
            passed: bool | None = bool(case["passed"])
            reason = case["reason"]
        elif category == "feed_only":
            case = None
            passed = None
            reason = verdict["reason"]
        else:
            case = _coverage_case(
                name, app, category, verdict["reason"], d,
                {"frames_total": frames, "missing_evidence": list(index.missing_evidence) if index else []},
            )
            passed = False
            reason = verdict["reason"]
        if case is not None:
            case["run_id"] = run_id
            case["playback_evidence"] = evidence
            case["local_category"] = category
            cases.append(case)
        rows.append({
            "run_id": run_id,
            "dir": d.name,
            "name": name,
            "app": app,
            "category": category,
            "passed": passed,
            "reason": reason,
            "frames_total": frames,
            "feed_frames": len(index.feed_sample) if index is not None else 0,
            "playback_evidence": evidence,
        })
    return cases, rows, info


def _row_key(row: dict[str, Any]) -> str:
    return f"{row['run_id']}:{row['category']}:{row['passed']}"


def _coverage_summary(rows: list[dict[str, Any]], apps: list[str]) -> dict[str, Any]:
    app_rows: dict[str, list[dict[str, Any]]] = {a: [] for a in apps}
    for row in rows:
        app_rows.setdefault(row["app"], []).append(row)
    by_app: dict[str, Any] = {}
    for app, items in app_rows.items():
        if app not in apps and not items:
            continue
        entry: dict[str, Any] = {cat: sum(r["category"] == cat for r in items) for cat in CATEGORIES}
        entry["failed"] = sum(r["passed"] is False for r in items)
        entry["verified_playback_proofs"] = sum(r["playback_evidence"]["verified_proofs"] for r in items)
        entry["coverage_id"] = f"nsf2-cov-{app}-{_digest(*sorted(_row_key(r) for r in items))}"
        by_app[app] = entry
    overall = _digest(*sorted(_row_key(r) for r in rows))
    return {"apps": by_app, "coverage_id": f"nsf2-cov-{overall}"}


def _strict_summary(cases: list[dict[str, Any]], apps: list[str]) -> dict[str, Any]:
    """Strict exit per app: 1 when any case of that app failed. Same rule as the old CLI, split per app."""
    groups: dict[str, list[dict[str, Any]]] = {a: [] for a in apps}
    for c in cases:
        groups.setdefault(c["app"], []).append(c)
    out: dict[str, Any] = {}
    for app, items in groups.items():
        failed = sum(not c["passed"] for c in items)
        out[app] = {"exit_code": int(failed > 0), "failed": failed, "cases": len(items)}
    return {"exit_code": max((v["exit_code"] for v in out.values()), default=0), "apps": out}


def run_nsf2_local(
    apps: list[str],
    *,
    niche_dir: Path = nr.DEFAULT_NICHE_DIR,
    main_nichebench_dir: Path = nr.DEFAULT_MAIN_NICHEBENCH_DIR,
    s11_dir: Path = nr.DEFAULT_S11_DIR,
    local_dir: Path | None = DEFAULT_LOCAL_DIR,
    sample_feed: int = 20,
    include_legacy: bool = True,
) -> dict[str, Any]:
    """Run the historical replay, then add the local root. ``local_dir=None`` turns the local root off."""
    report = nr.run_nsf2_offline(
        apps,
        niche_dir=niche_dir,
        main_nichebench_dir=main_nichebench_dir,
        s11_dir=s11_dir,
        sample_feed=sample_feed,
        include_legacy=include_legacy,
    )
    local_cov: dict[str, Any] = {
        "enabled": local_dir is not None,
        "path": str(local_dir) if local_dir is not None else "",
        "missing_dir": False,
        "found_dirs": 0,
        "deduped_root": "",
        "deduped": [],
        "skipped_other_app": 0,
        "rows": [],
    }
    local_cases: list[dict[str, Any]] = []
    rows: list[dict[str, Any]] = []

    if local_dir is not None:
        local_key = _path_key(local_dir)
        roots = {"niche": niche_dir, "main_nichebench": main_nichebench_dir, "s11": s11_dir}
        same = next((n for n, p in roots.items() if _path_key(p) == local_key), "")
        if same:
            local_cov["deduped_root"] = same
        elif not local_dir.is_dir():
            local_cov["missing_dir"] = True
        else:
            historical_keys = {
                _path_key(d)
                for root in (niche_dir, main_nichebench_dir)
                if root.is_dir()
                for d in root.iterdir()
                if d.is_dir()
            }
            taken = {c["name"] for c in report["cases"]}
            local_cases, rows, info = _replay_local_root(apps, local_dir, historical_keys, taken, sample_feed)
            local_cov.update(info)
    local_cov["rows"] = rows

    report["sources"][LOCAL_SOURCE] = {
        "path": local_cov["path"],
        "found_dirs": local_cov["found_dirs"],
        "selected": sum(r["category"] == "replayed" for r in rows),
        "missing_dir": local_cov["missing_dir"],
        "enabled": local_cov["enabled"],
        "deduped_root": local_cov["deduped_root"],
    }

    if local_cases:
        legacy = [c for c in report["cases"] if c["source"] == "legacy"]
        rest = [c for c in report["cases"] if c["source"] != "legacy"]
        report["cases"] = rest + local_cases + legacy
        observed = [c for c in report["cases"] if c["evidence_kind"] == "observed"]
        observed_apps = nr._aggregate_group(observed, apps)
        report["apps"] = observed_apps
        report["observed"] = {
            "total_cases": len(observed),
            "apps": observed_apps,
            "roles": nr._aggregate_roles(observed),
        }
        recorded = [
            c for c in report["cases"]
            if c["evidence_kind"] != "coverage" and isinstance(c.get("recorded"), dict) and c["recorded"].get("available")
        ]
        report["recorded"]["total_cases"] = len(recorded)
        report["recorded"]["apps"] = nr._aggregate_recorded_by_app(recorded, apps)
    report["by_source"][LOCAL_SOURCE] = nr._aggregate_group(
        [c for c in local_cases if c["evidence_kind"] == "observed"], apps
    )

    report["coverage"] = {"local": local_cov, **_coverage_summary(rows, apps)}
    report["strict"] = _strict_summary(report["cases"], apps)
    return report


def format_local_report(report: dict[str, Any]) -> str:
    """The standard NSF2 text report plus the local coverage and strict sections."""
    lines = [nr.format_nsf2_report(report), ""]
    cov = report["coverage"]
    local = cov["local"]
    state = "off" if not local["enabled"] else (
        f"same path as {local['deduped_root']} root" if local["deduped_root"] else
        ("missing" if local["missing_dir"] else f"{local['found_dirs']} dirs")
    )
    lines.append(f"=== LOCAL COVERAGE ({local['path'] or 'off'}: {state}; id {cov['coverage_id']}) ===")
    lines.append("app       | replayed | feed_only | incomplete | empty | unknown | failed | verified_proofs | coverage_id")
    lines.append("----------+----------+-----------+------------+-------+---------+--------+-----------------+------------")
    for app, row in cov["apps"].items():
        lines.append(
            f"{app:9} | {row['replayed']:8} | {row['feed_only']:9} | {row['incomplete']:10} | {row['empty']:5} | "
            f"{row['unknown']:7} | {row['failed']:6} | {row['verified_playback_proofs']:15} | {row['coverage_id']}"
        )
    for r in local["rows"]:
        verdict = {True: "PASS", False: "FAIL", None: "N/A "}[r["passed"]]
        pe = r["playback_evidence"]
        pe_bit = f" playback_proofs={pe['verified_proofs']}" if pe["present"] else ""
        lines.append(f"{verdict} [local:{r['category']}] {r['run_id']} {r['dir']}{pe_bit}: {r['reason']}")
    if local["deduped"]:
        lines.append("deduped identical paths: " + ", ".join(local["deduped"]))
    strict = report["strict"]
    parts = ", ".join(f"{a}={v['exit_code']}" for a, v in strict["apps"].items())
    lines.append(f"strict exit: {strict['exit_code']} ({parts})")
    return "\n".join(lines)

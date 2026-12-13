"""[NFP] Failure catalogue: group every failed_before_post / unsure_after_post journal row by root cause.

Reads data/robot.db (read-only) and data/logs/<date>.log. Prints markdown (or JSON with --json).
The classes live in `robotapp/nfp/classes.py`, the same list the replay suite uses.

    python tools/nfp_catalogue.py > docs/never-fail-posting/baseline-table.md
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import sys
from collections import defaultdict
from datetime import datetime, timedelta
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from robotapp.nfp.classes import CLASSES, classify  # noqa: E402


def data_dir() -> Path:
    env = os.environ.get("ROBOTAPP_DATA")
    return Path(env) if env else REPO / "data"


def rows(db: Path, since: str | None = None):
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    q = ("select id, job_id, upload_id, platform, event, at, detail from journal "
         "where event in ('failed_before_post','unsure_after_post') ")
    args: list = []
    if since:
        q += "and at >= ? "
        args.append(since)
    q += "order by id"
    out = []
    for rid, job, up, pl, ev, at, detail in con.execute(q, args):
        try:
            reason = json.loads(detail).get("reason", detail) if detail else ""
        except Exception:  # noqa: BLE001
            reason = detail or ""
        out.append({"id": rid, "job": job, "upload": up, "platform": pl, "event": ev, "at": at, "reason": str(reason)})
    return out


_WARN = re.compile(r"^(\d\d):(\d\d):(\d\d) (WARNING|ERROR)")


def evidence(logs: Path, at: str, platform: str, n: int = 3) -> list[str]:
    """The last `n` warning lines of that platform in the 4 minutes before the journal row."""
    try:
        when = datetime.fromisoformat(at)
    except ValueError:
        return []
    f = logs / f"{when:%Y-%m-%d}.log"
    if not f.exists():
        return []
    lo = when - timedelta(minutes=4)
    hits: list[str] = []
    for line in f.read_text(encoding="utf-8", errors="replace").splitlines():
        m = _WARN.match(line)
        if not m:
            continue
        t = when.replace(hour=int(m[1]), minute=int(m[2]), second=int(m[3]), microsecond=0)
        if lo <= t <= when + timedelta(seconds=5) and (platform[:5] in line.lower() or "step" in line):
            hits.append(line[:230])
    return hits[-n:]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--since")
    ap.add_argument("--evidence", type=int, default=2, help="evidence rows per class")
    args = ap.parse_args()
    d = data_dir()
    rs = rows(d / "robot.db", args.since)
    by: dict[str, list[dict]] = defaultdict(list)
    for r in rs:
        r["cls"] = classify(r["platform"], r["event"], r["reason"])
        by[r["cls"]].append(r)
    if args.json:
        print(json.dumps({k: len(v) for k, v in by.items()}, indent=1))
        return 0
    print(f"{len(rs)} rows: {sum(1 for r in rs if r['event']=='failed_before_post')} failed_before_post, "
          f"{sum(1 for r in rs if r['event']=='unsure_after_post')} unsure_after_post\n")
    print("| class | n | platform | first | last | status |\n|---|---|---|---|---|---|")
    order = sorted(by, key=lambda k: -len(by[k]))
    for k in order:
        v = by[k]
        info = CLASSES.get(k)
        pls = ",".join(sorted({(r["platform"] or "?")[:2] for r in v}))
        print(f"| `{k}` | {len(v)} | {pls} | {v[0]['at'][:10]} | {v[-1]['at'][:10]} | {info.status if info else '?'} |")
    print()
    for k in order:
        v = by[k]
        info = CLASSES.get(k)
        print(f"### `{k}` ({len(v)})\n")
        if info:
            print(f"- Root cause: {info.root}\n- Fix / guard: {info.fix}\n")
        for r in v[-args.evidence:]:
            print(f"- journal #{r['id']} {r['platform']} {r['event']} {r['at'][:19]}: `{r['reason'][:200]}`")
            for line in evidence(d / "logs", r["at"], r["platform"] or ""):
                print(f"  - log: `{line}`")
        print()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

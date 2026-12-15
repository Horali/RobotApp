"""Run the NSF2 whole-session offline benchmark or delegate guarded live probes."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOOLS_DIR = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

from nsf2_replay import (
    DEFAULT_MAIN_NICHEBENCH_DIR,
    DEFAULT_NICHE_DIR,
    DEFAULT_S11_DIR,
    format_nsf2_report,
    run_nsf2_offline,
)
from robotapp.warmup.nichebench import main as legacy_main
from robotapp.warmup.seedbench import normalize_apps


def main(argv: list[str] | None = None) -> int:
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    if "--live" in raw_argv:
        return legacy_main(raw_argv)

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--app", default="all", help="all, ig, tt, yt, or a comma-separated list")
    parser.add_argument("--niche-dir", type=Path, default=DEFAULT_NICHE_DIR, help="RobotApp-niche/data/nichebench path")
    parser.add_argument(
        "--main-nichebench-dir",
        type=Path,
        default=DEFAULT_MAIN_NICHEBENCH_DIR,
        help="RobotApp/data/nichebench path",
    )
    parser.add_argument("--s11-dir", type=Path, default=DEFAULT_S11_DIR, help="RobotApp/data/s11-2026-12-14 path")
    parser.add_argument("--sample-feed", type=int, default=20, help="score up to 20 feed items, or 0 to skip")
    parser.add_argument("--no-legacy", action="store_true", help="omit modeled legacy scenarios")
    parser.add_argument("--json", action="store_true", help="print the full report as JSON")
    parser.add_argument("--strict", action="store_true", help="exit 1 if any replay fails")
    args = parser.parse_args(raw_argv)

    if not 0 <= args.sample_feed <= 20:
        parser.error("--sample-feed must be between 0 and 20")

    try:
        report = run_nsf2_offline(
            normalize_apps(args.app),
            niche_dir=args.niche_dir,
            main_nichebench_dir=args.main_nichebench_dir,
            s11_dir=args.s11_dir,
            sample_feed=args.sample_feed,
            include_legacy=not args.no_legacy,
        )
    except (ValueError, OSError) as exc:
        parser.error(str(exc))

    print(json.dumps(report, indent=2) if args.json else format_nsf2_report(report))
    return int(args.strict and any(not c["passed"] for c in report["cases"]))


if __name__ == "__main__":
    raise SystemExit(main())

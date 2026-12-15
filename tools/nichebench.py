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

from nsf2_local import DEFAULT_LOCAL_DIR, format_local_report, resolve_roots, run_nsf2_local
from nsf2_replay import (  # noqa: F401 - kept importable from this module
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
    # Root options default to None so the run can tell "given" from "default".
    # The real defaults are filled in by resolve_roots (same values as before).
    parser.add_argument(
        "--niche-dir", type=Path, default=None,
        help=f"RobotApp-niche/data/nichebench path (default {DEFAULT_NICHE_DIR})",
    )
    parser.add_argument(
        "--main-nichebench-dir",
        type=Path,
        default=None,
        help=f"RobotApp/data/nichebench path (default {DEFAULT_MAIN_NICHEBENCH_DIR})",
    )
    parser.add_argument(
        "--s11-dir", type=Path, default=None,
        help=f"RobotApp/data/s11-2026-12-14 path (default {DEFAULT_S11_DIR})",
    )
    local = parser.add_mutually_exclusive_group()
    local.add_argument(
        "--local-dir", type=Path, default=None,
        help=f"new worktree captures to replay with the historical roots (default {DEFAULT_LOCAL_DIR}, "
        "used only when no other root is given)",
    )
    local.add_argument("--no-local", action="store_true", help="do not replay the local worktree captures")
    parser.add_argument("--sample-feed", type=int, default=20, help="score up to 20 feed items, or 0 to skip")
    parser.add_argument("--no-legacy", action="store_true", help="omit modeled legacy scenarios")
    parser.add_argument("--json", action="store_true", help="print the full report as JSON")
    parser.add_argument("--strict", action="store_true", help="exit 1 if any replay fails")
    args = parser.parse_args(raw_argv)

    if not 0 <= args.sample_feed <= 20:
        parser.error("--sample-feed must be between 0 and 20")

    try:
        roots = resolve_roots(args.niche_dir, args.main_nichebench_dir, args.s11_dir, args.local_dir, args.no_local)
        report = run_nsf2_local(
            normalize_apps(args.app),
            **roots,
            sample_feed=args.sample_feed,
            include_legacy=not args.no_legacy,
        )
    except (ValueError, OSError) as exc:
        parser.error(str(exc))

    print(json.dumps(report, indent=2) if args.json else format_local_report(report))
    return int(args.strict and report["strict"]["exit_code"])


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
"""Unified offline red-team measurement harness across all 18 warmup-stack branches + explore/redteam.

Usage:
    python tools/redteam_measure.py                           # full measure across all branches
    python tools/redteam_measure.py --write-md docs/redteam-baseline.md
    python tools/redteam_measure.py --branches robotapp:feat/phone-slot-swap,clipmaker:feat/phone-sync
    python tools/redteam_measure.py --jobs 3 --pytest-workers 4

Offline only: never touches any phone, ADB device, live browser profile, or secrets.
"""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import datetime, timezone, timedelta
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import threading
import time
import xml.etree.ElementTree as ET


PROJECTS_ROOT = Path(r"C:\Users\child\PROJECTS")
REDTEAM_ROOT = Path(__file__).resolve().parents[1]
FINDINGS_PATH = REDTEAM_ROOT / "docs" / "redteam-findings.md"
ROBOTAPP_SITE_PACKAGES = PROJECTS_ROOT / "RobotApp" / ".venv" / "Lib" / "site-packages"
CLIPMAKER_SITE_PACKAGES = PROJECTS_ROOT / "ClipMaker" / ".venv" / "Lib" / "site-packages"

WIB = timezone(timedelta(hours=7))
_CB_SEMAPHORE = threading.Semaphore(1)


@dataclass(frozen=True)
class BranchSpec:
    key: str
    repo: str  # "robotapp" | "clipmaker" | "custombrowser"
    branch: str
    path: Path
    harness_only: bool = False  # True for explore/redteam (runs redteam tests)


BRANCHES: tuple[BranchSpec, ...] = (
    # RobotApp (7 feature branches + 1 redteam harness)
    BranchSpec("robotapp:feat/phone-slot-swap", "robotapp", "feat/phone-slot-swap", PROJECTS_ROOT / "RobotApp-slotswap"),
    BranchSpec("robotapp:feat/watch-variety", "robotapp", "feat/watch-variety", PROJECTS_ROOT / "RobotApp-watchvariety"),
    BranchSpec("robotapp:feat/tiktok-google-signin", "robotapp", "feat/tiktok-google-signin", PROJECTS_ROOT / "RobotApp-ttgoogle"),
    BranchSpec("robotapp:feat/phone-health-guard", "robotapp", "feat/phone-health-guard", PROJECTS_ROOT / "RobotApp-phonehealth"),
    BranchSpec("robotapp:feat/brand-files", "robotapp", "feat/brand-files", PROJECTS_ROOT / "RobotApp-brandfiles"),
    BranchSpec("robotapp:feat/devloop-email-codes", "robotapp", "feat/devloop-email-codes", PROJECTS_ROOT / "RobotApp-devloop-codes"),
    BranchSpec("robotapp:explore/shared-niche", "robotapp", "explore/shared-niche", PROJECTS_ROOT / "RobotApp-shared"),
    BranchSpec("robotapp:explore/redteam", "robotapp", "explore/redteam", PROJECTS_ROOT / "RobotApp-redteam", harness_only=True),
    # ClipMaker (6 feature branches)
    BranchSpec("clipmaker:feat/phone-sync", "clipmaker", "feat/phone-sync", PROJECTS_ROOT / "ClipMaker-phonesync"),
    BranchSpec("clipmaker:feat/search-plan", "clipmaker", "feat/search-plan", PROJECTS_ROOT / "ClipMaker-searchplan"),
    BranchSpec("clipmaker:feat/brand-files", "clipmaker", "feat/brand-files", PROJECTS_ROOT / "ClipMaker-brandfiles"),
    BranchSpec("clipmaker:feat/warmup-view", "clipmaker", "feat/warmup-view", PROJECTS_ROOT / "ClipMaker-warmupview"),
    BranchSpec("clipmaker:feat/laptop-warmup-parity", "clipmaker", "feat/laptop-warmup-parity", PROJECTS_ROOT / "ClipMaker-laptop"),
    BranchSpec("clipmaker:feat/devloop-email-codes", "clipmaker", "feat/devloop-email-codes", PROJECTS_ROOT / "ClipMaker-devloop-codes"),
    # CustomBrowser (5 feature branches)
    BranchSpec("custombrowser:feat/brand-setup-ui", "custombrowser", "feat/brand-setup-ui", PROJECTS_ROOT / "CustomBrowser-brandsetup"),
    BranchSpec("custombrowser:feat/search-plan", "custombrowser", "feat/search-plan", PROJECTS_ROOT / "CustomBrowser-searchplan"),
    BranchSpec("custombrowser:feat/brand-files", "custombrowser", "feat/brand-files", PROJECTS_ROOT / "CustomBrowser-brandfiles"),
    BranchSpec("custombrowser:feat/warmup-view", "custombrowser", "feat/warmup-view", PROJECTS_ROOT / "CustomBrowser-warmupview"),
    BranchSpec("custombrowser:feat/devloop-email-codes", "custombrowser", "feat/devloop-email-codes", PROJECTS_ROOT / "CustomBrowser-devloop-codes"),
)


@dataclass
class BranchResult:
    key: str
    repo: str
    branch: str
    head_sha: str = ""
    passed: int = 0
    failed: int = 0
    errors: int = 0
    skipped: int = 0
    redteam_passed: int = 0
    redteam_failed: int = 0
    typecheck_ok: bool | None = None
    elapsed_s: float = 0.0
    returncode: int = 0
    failing_tests: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


def _git_head(path: Path) -> str:
    res = subprocess.run(["git", "-C", str(path), "rev-parse", "--short", "HEAD"], capture_output=True, text=True)
    return res.stdout.strip() if res.returncode == 0 else "unknown"


def _is_redteam_testcase(classname: str, filename: str, name: str) -> bool:
    hay = f"{classname} {filename} {name}".lower()
    return ("test_redteam" in hay) or ("redteam-" in hay) or ("redteam_" in hay)


def _parse_junit_xml(xml_path: Path) -> tuple[int, int, int, int, int, int, list[str]]:
    """Return (passed, failed, errors, skipped, rt_passed, rt_failed, failing_names)."""
    if not xml_path.is_file() or xml_path.stat().st_size == 0:
        return 0, 0, 0, 0, 0, 0, []
    try:
        tree = ET.parse(xml_path)
    except ET.ParseError as exc:
        return 0, 0, 1, 0, 0, 0, [f"junit_parse_error:{exc}"]
    root = tree.getroot()
    passed = failed = errors = skipped = rt_passed = rt_failed = 0
    failing: list[str] = []
    for tc in root.iter("testcase"):
        classname = tc.attrib.get("classname", "")
        filename = tc.attrib.get("file", "")
        name = tc.attrib.get("name", "")
        is_rt = _is_redteam_testcase(classname, filename, name)
        has_fail = tc.find("failure") is not None
        has_err = tc.find("error") is not None
        has_skip = tc.find("skipped") is not None
        label = f"{classname}::{name}" if classname and classname != "test" else (
            f"{Path(filename).name}::{name}" if filename else name
        )
        if has_fail:
            failed += 1
            if is_rt:
                rt_failed += 1
            failing.append(label)
        elif has_err:
            errors += 1
            if is_rt:
                rt_failed += 1
            failing.append(f"ERROR:{label}")
        elif has_skip:
            skipped += 1
        else:
            passed += 1
            if is_rt:
                rt_passed += 1
    return passed, failed, errors, skipped, rt_passed, rt_failed, failing


def _run_pytest(
    worktree: Path,
    site_packages: Path,
    extra_args: list[str],
    junit_path: Path,
    basetemp: Path,
    timeout_s: int,
) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] = "1"
    env["PYTHONPATH"] = f"{worktree};{site_packages}"
    env["PYTHONUTF8"] = "1"
    env["ROBOTAPP_OFFLINE_ONLY"] = "1"
    # Prevent accidental Electron/ADB usage
    env.pop("ELECTRON_RUN_AS_NODE", None)
    cmd = [
        sys.executable,
        "-m",
        "pytest",
        f"--junitxml={junit_path}",
        f"--basetemp={basetemp}",
        "-q",
        "--tb=line",
        *extra_args,
    ]
    return subprocess.run(
        cmd,
        cwd=str(worktree),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout_s,
    )


def _run_sharded_pytest(
    worktree: Path,
    site_packages: Path,
    test_files: list[str],
    shards: int,
    timeout_s: int,
    td_path: Path,
    prefix: str = "shard",
) -> tuple[int, int, int, int, int, int, int, list[str]]:
    """Run plain pytest across disjoint file shards (avoids xdist worker collection crashes on Windows)."""
    if not test_files:
        return 0, 0, 0, 0, 0, 0, 0, []
    n_shards = max(1, min(shards, len(test_files)))
    buckets: list[list[str]] = [[] for _ in range(n_shards)]
    for idx, tf in enumerate(test_files):
        buckets[idx % n_shards].append(tf)

    def _run_bucket(i: int, files: list[str]) -> tuple[int, int, int, int, int, int, int, list[str]]:
        xml_path = td_path / f"{prefix}_{i}.xml"
        basetemp = td_path / f"{prefix}_tmp_{i}"
        try:
            proc = _run_pytest(worktree, site_packages, files, xml_path, basetemp, timeout_s)
            p, f, e, s, rtp, rtf, fails = _parse_junit_xml(xml_path)
            # pytest exit code 5 means "no tests collected" (e.g., standalone script-style tests that ran assertions on import)
            rc = 0 if proc.returncode == 5 else proc.returncode
            if rc != 0 and (f + e) == 0:
                e += 1
                tail = (proc.stdout + "\n" + proc.stderr).strip().splitlines()[-5:]
                fails.append(f"{prefix}_{i}_rc{rc}:" + " | ".join(tail))
            return rc, p, f, e, s, rtp, rtf, fails
        except subprocess.TimeoutExpired:
            return 124, 0, 0, 1, 0, 0, 0, [f"TIMEOUT:{prefix}_{i} after {timeout_s}s"]

    tot_rc = tot_p = tot_f = tot_e = tot_s = tot_rtp = tot_rtf = 0
    all_fails: list[str] = []
    with ThreadPoolExecutor(max_workers=n_shards) as pool:
        futs = [pool.submit(_run_bucket, i, b) for i, b in enumerate(buckets) if b]
        for fut in as_completed(futs):
            rc, p, f, e, s, rtp, rtf, fails = fut.result()
            if rc != 0 and tot_rc == 0:
                tot_rc = rc
            tot_p += p
            tot_f += f
            tot_e += e
            tot_s += s
            tot_rtp += rtp
            tot_rtf += rtf
            all_fails.extend(fails)
    return tot_rc, tot_p, tot_f, tot_e, tot_s, tot_rtp, tot_rtf, all_fails


def _run_robotapp_branch(spec: BranchSpec, workers: int, timeout_s: int) -> BranchResult:
    t0 = time.monotonic()
    res = BranchResult(key=spec.key, repo=spec.repo, branch=spec.branch, head_sha=_git_head(spec.path))
    tests_dir = spec.path / "tests"
    with tempfile.TemporaryDirectory(prefix="rt_ra_") as td:
        td_path = Path(td)
        if spec.harness_only:
            files = sorted(str(p.relative_to(spec.path)) for p in tests_dir.glob("test_redteam_*.py"))
            if not files:
                res.notes.append("no test_redteam_*.py yet")
                res.elapsed_s = time.monotonic() - t0
                return res
        else:
            files = sorted(str(p.relative_to(spec.path)) for p in tests_dir.rglob("test_*.py"))
        rc, p, f, e, s, rtp, rtf, fails = _run_sharded_pytest(
            spec.path, ROBOTAPP_SITE_PACKAGES, files, workers, timeout_s, td_path, prefix="ra"
        )
        res.returncode = rc
        res.passed, res.failed, res.errors, res.skipped = p, f, e, s
        res.redteam_passed, res.redteam_failed = rtp, rtf
        res.failing_tests = fails
    res.elapsed_s = time.monotonic() - t0
    return res


def _run_clipmaker_branch(spec: BranchSpec, workers: int, timeout_s: int) -> BranchResult:
    t0 = time.monotonic()
    res = BranchResult(key=spec.key, repo=spec.repo, branch=spec.branch, head_sha=_git_head(spec.path))
    tests_dir = spec.path / "tests"
    # Standalone script tests / manual interactive scripts excluded from pytest discovery
    skip_names = {"test_look.py", "test_upload.py", "test_youtube_dive.py"}
    with tempfile.TemporaryDirectory(prefix="rt_cm_") as td:
        td_path = Path(td)
        main_files = sorted(
            str(p.relative_to(spec.path))
            for p in tests_dir.rglob("test_*.py")
            if "manual" not in p.relative_to(tests_dir).parts and p.name not in skip_names
        )
        rc, p1, f1, e1, s1, rtp1, rtf1, fails1 = _run_sharded_pytest(
            spec.path, CLIPMAKER_SITE_PACKAGES, main_files, workers, timeout_s, td_path, prefix="cm"
        )
        res.passed += p1
        res.failed += f1
        res.errors += e1
        res.skipped += s1
        res.redteam_passed += rtp1
        res.redteam_failed += rtf1
        res.failing_tests.extend(fails1)

        # Pass 2: isolated test_youtube_dive.py (monkeypatches asyncio.sleep at import time)
        if (tests_dir / "test_youtube_dive.py").is_file():
            rc2, p2, f2, e2, s2, rtp2, rtf2, fails2 = _run_sharded_pytest(
                spec.path, CLIPMAKER_SITE_PACKAGES, ["tests/test_youtube_dive.py"], 1, 180, td_path, prefix="yt"
            )
            res.passed += p2
            res.failed += f2
            res.errors += e2
            res.skipped += s2
            res.redteam_passed += rtp2
            res.redteam_failed += rtf2
            res.failing_tests.extend(fails2)
            if rc2 != 0 and rc == 0:
                rc = rc2
        res.returncode = rc
    res.elapsed_s = time.monotonic() - t0
    return res


def _run_custombrowser_branch(spec: BranchSpec, timeout_s: int) -> BranchResult:
    with _CB_SEMAPHORE:
        return _run_custombrowser_branch_inner(spec, timeout_s)


def _run_custombrowser_branch_inner(spec: BranchSpec, timeout_s: int) -> BranchResult:
    t0 = time.monotonic()
    res = BranchResult(key=spec.key, repo=spec.repo, branch=spec.branch, head_sha=_git_head(spec.path))
    app_dir = spec.path / "app"
    env = os.environ.copy()
    env.pop("ELECTRON_RUN_AS_NODE", None)
    npm_cmd = "npm.cmd" if os.name == "nt" else "npm"
    npx_cmd = "npx.cmd" if os.name == "nt" else "npx"

    try:
        # 1) Typecheck
        tc = subprocess.run(
            [npm_cmd, "run", "typecheck"],
            cwd=str(app_dir),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=180,
        )
        res.typecheck_ok = tc.returncode == 0
        if tc.returncode != 0:
            res.failed += 1
            res.returncode = tc.returncode
            tail = (tc.stdout + "\n" + tc.stderr).strip().splitlines()[-5:]
            res.failing_tests.append("typecheck_failed:" + " | ".join(tail))

        # 2) Compile main TS needed by CJS unit tests
        tsc = subprocess.run(
            [npx_cmd, "tsc", "-p", "tsconfig.json"],
            cwd=str(app_dir),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=180,
        )
        if tsc.returncode != 0:
            res.errors += 1
            res.returncode = tsc.returncode
            tail = (tsc.stdout + "\n" + tsc.stderr).strip().splitlines()[-5:]
            res.failing_tests.append("tsc_main_failed:" + " | ".join(tail))
            res.elapsed_s = time.monotonic() - t0
            return res

        # 3) Run all *.test.cjs unit tests with JUnit XML output
        test_files = sorted(str(p) for p in (app_dir / "tests").glob("*.test.cjs"))
        if not test_files:
            res.notes.append("no *.test.cjs found")
            res.elapsed_s = time.monotonic() - t0
            return res

        with tempfile.TemporaryDirectory(prefix="rt_cb_") as td:
            xml_path = Path(td) / "node.xml"
            nt = subprocess.run(
                [
                    "node",
                    "--test",
                    "--test-concurrency=1",
                    "--test-reporter=junit",
                    f"--test-reporter-destination={xml_path}",
                    *test_files,
                ],
                cwd=str(app_dir),
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout_s,
            )
            p, f, e, s, rtp, rtf, fails = _parse_junit_xml(xml_path)
            res.passed += p
            res.failed += f
            res.errors += e
            res.skipped += s
            res.redteam_passed += rtp
            res.redteam_failed += rtf
            res.failing_tests.extend(fails)
            if nt.returncode != 0:
                res.returncode = nt.returncode
                if (f + e) == 0:
                    res.errors += 1
                    tail = (nt.stdout + "\n" + nt.stderr).strip().splitlines()[-5:]
                    res.failing_tests.append("node_test_nonzero:" + " | ".join(tail))
    except subprocess.TimeoutExpired:
        res.returncode = 124
        res.errors += 1
        res.failing_tests.append(f"TIMEOUT after {timeout_s}s")

    res.elapsed_s = time.monotonic() - t0
    return res


def check_cross_branch_sync() -> list[tuple[str, bool, str]]:
    """Run read-only cross-branch byte-identity and drift checks."""
    checks: list[tuple[str, bool, str]] = []

    def _run_sync(name: str, cwd: Path, site_pkgs: Path, cmd: list[str]) -> None:
        env = os.environ.copy()
        env["PYTHONPATH"] = f"{cwd};{site_pkgs}"
        proc = subprocess.run(cmd, cwd=str(cwd), env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
        msg = (proc.stdout.strip() or proc.stderr.strip()).splitlines()[-1] if (proc.stdout.strip() or proc.stderr.strip()) else f"rc={proc.returncode}"
        checks.append((name, proc.returncode == 0, msg))

    _run_sync(
        "brand_files sync (feat/brand-files: CM vs RA)",
        PROJECTS_ROOT / "ClipMaker-brandfiles",
        CLIPMAKER_SITE_PACKAGES,
        [sys.executable, "tools/sync_brand_files.py", "--check", "--from-disk", "--robotapp", str(PROJECTS_ROOT / "RobotApp-brandfiles")],
    )
    _run_sync(
        "brand_files sync (phone-sync vs phone-slot-swap)",
        PROJECTS_ROOT / "ClipMaker-phonesync",
        CLIPMAKER_SITE_PACKAGES,
        [sys.executable, "tools/sync_brand_files.py", "--check", "--from-disk", "--robotapp", str(PROJECTS_ROOT / "RobotApp-slotswap")],
    )
    _run_sync(
        "niche_core + laptop_rules sync (laptop vs shared-niche)",
        PROJECTS_ROOT / "ClipMaker-laptop",
        CLIPMAKER_SITE_PACKAGES,
        [sys.executable, "tools/sync_laptop_rules.py", "--check", "--from-disk", "--robotapp", str(PROJECTS_ROOT / "RobotApp-shared")],
    )

    # Check brand_files.py & schema.json identity between ClipMaker-brandfiles and ClipMaker-searchplan
    for rel in ("brand_files.py", "presets/brands/schema.json"):
        p_bf = PROJECTS_ROOT / "ClipMaker-brandfiles" / rel
        p_sp = PROJECTS_ROOT / "ClipMaker-searchplan" / rel
        if p_bf.is_file() and p_sp.is_file():
            same = p_bf.read_text(encoding="utf-8").replace("\r\n", "\n") == p_sp.read_text(encoding="utf-8").replace("\r\n", "\n")
            checks.append((f"{rel} identity (CM brand-files vs search-plan)", same, "match" if same else "DRIFT"))
        else:
            checks.append((f"{rel} identity (CM brand-files vs search-plan)", False, "missing file"))

    return checks


def parse_findings(path: Path = FINDINGS_PATH) -> dict[str, dict[str, int]]:
    """Parse docs/redteam-findings.md summary table into {severity: {open, closed, other}}."""
    counts: dict[str, dict[str, int]] = {
        sev: {"open": 0, "closed": 0, "other": 0}
        for sev in ("CRITICAL", "HIGH", "MEDIUM", "LOW")
    }
    if not path.is_file():
        return counts
    row_re = re.compile(r"^\|\s*(RT-\d+)\s*\|\s*([A-Z]+)\s*\|\s*([^|]+?)\s*\|")
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        m = row_re.match(line.strip())
        if not m:
            continue
        _fid, sev, status = m.group(1), m.group(2).upper(), m.group(3).strip().upper()
        if sev not in counts:
            continue
        if status.startswith("OPEN"):
            counts[sev]["open"] += 1
        elif status.startswith(("FIXED", "CLOSED", "VERIFIED")):
            counts[sev]["closed"] += 1
        else:
            counts[sev]["other"] += 1
    return counts


def render_markdown(
    results: list[BranchResult],
    sync_checks: list[tuple[str, bool, str]],
    findings: dict[str, dict[str, int]],
    total_elapsed_s: float,
) -> str:
    now_wib = datetime.now(WIB).strftime("%Y-%m-%d %H:%M:%S WIB")
    lines: list[str] = [
        "# Red-Team Warmup Stack Measurement",
        "",
        f"- **Timestamp:** `{now_wib}`",
        f"- **Elapsed:** `{total_elapsed_s:.1f}s`",
        f"- **Branches measured:** `{len(results)}`",
        "",
        "## 1. Per-Branch Test Suite Results",
        "",
        "| Branch | HEAD | Passed | Failed | Errors | Skipped | RT Tests (Pass/Fail) | Typecheck | Time (s) | Status |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: | --- | ---: | --- |",
    ]
    tot_p = tot_f = tot_e = tot_s = tot_rtp = tot_rtf = 0
    for r in results:
        tot_p += r.passed
        tot_f += r.failed
        tot_e += r.errors
        tot_s += r.skipped
        tot_rtp += r.redteam_passed
        tot_rtf += r.redteam_failed
        tc = "N/A" if r.typecheck_ok is None else ("PASS" if r.typecheck_ok else "FAIL")
        status = "GREEN" if (r.returncode == 0 and r.failed == 0 and r.errors == 0) else "FAIL"
        lines.append(
            f"| `{r.key}` | `{r.head_sha}` | {r.passed} | {r.failed} | {r.errors} | {r.skipped} | "
            f"{r.redteam_passed}/{r.redteam_failed} | {tc} | {r.elapsed_s:.1f} | **{status}** |"
        )
    lines.append(
        f"| **TOTAL** | — | **{tot_p}** | **{tot_f}** | **{tot_e}** | **{tot_s}** | "
        f"**{tot_rtp}/{tot_rtf}** | — | **{total_elapsed_s:.1f}** | — |"
    )

    lines.extend([
        "",
        "## 2. Findings Open / Closed by Severity (`docs/redteam-findings.md`)",
        "",
        "| Severity | Open | Closed | Other (Owner/Deferred) | Total |",
        "| --- | ---: | ---: | ---: | ---: |",
    ])
    for sev in ("CRITICAL", "HIGH", "MEDIUM", "LOW"):
        c = findings[sev]
        tot = c["open"] + c["closed"] + c["other"]
        lines.append(f"| **{sev}** | {c['open']} | {c['closed']} | {c['other']} | {tot} |")

    lines.extend([
        "",
        "## 3. Cross-Branch Sync & Drift Checks",
        "",
        "| Check | Result | Detail |",
        "| --- | --- | --- |",
    ])
    for name, ok, detail in sync_checks:
        lines.append(f"| {name} | **{'PASS' if ok else 'FAIL'}** | `{detail}` |")

    lines.extend(["", "## 4. Failing Tests Detail", ""])
    any_fail = False
    for r in results:
        if r.failing_tests:
            any_fail = True
            lines.append(f"### `{r.key}` (`{r.head_sha}`)")
            for ft in r.failing_tests[:50]:
                lines.append(f"- `{ft}`")
            if len(r.failing_tests) > 50:
                lines.append(f"- *...and {len(r.failing_tests) - 50} more*")
            lines.append("")
    if not any_fail:
        lines.append("None (all measured branches passed cleanly).")
        lines.append("")

    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Run full test suites across all warmup-stack branches and report red-team metrics.")
    ap.add_argument("--branches", default="", help="Comma-separated subset of branch keys (default: all 19)")
    ap.add_argument("--jobs", type=int, default=3, help="Number of branches to test concurrently (default: 3)")
    ap.add_argument("--pytest-workers", type=int, default=4, help="xdist worker count per pytest branch (default: 4)")
    ap.add_argument("--timeout", type=int, default=900, help="Per-branch timeout in seconds (default: 900)")
    ap.add_argument("--write-md", type=Path, default=None, help="Write markdown report to this path")
    ap.add_argument("--write-json", type=Path, default=None, help="Write raw JSON results to this path")
    ap.add_argument("--findings-only", action="store_true", help="Skip tests and print findings + sync checks only")
    args = ap.parse_args(argv)

    selected = list(BRANCHES)
    if args.branches.strip():
        want = {b.strip() for b in args.branches.split(",") if b.strip()}
        selected = [b for b in BRANCHES if b.key in want or b.branch in want]
        if not selected:
            print(f"No branches matched: {want}", file=sys.stderr)
            return 2

    t_all = time.monotonic()
    results_map: dict[str, BranchResult] = {}

    if not args.findings_only:
        def _run_one(spec: BranchSpec) -> BranchResult:
            if not spec.path.is_dir():
                return BranchResult(key=spec.key, repo=spec.repo, branch=spec.branch, errors=1, returncode=2, failing_tests=[f"missing worktree {spec.path}"])
            if spec.repo == "robotapp":
                return _run_robotapp_branch(spec, args.pytest_workers, args.timeout)
            if spec.repo == "clipmaker":
                return _run_clipmaker_branch(spec, args.pytest_workers, args.timeout)
            return _run_custombrowser_branch(spec, args.timeout)

        with ThreadPoolExecutor(max_workers=max(1, args.jobs)) as pool:
            futs = {pool.submit(_run_one, spec): spec for spec in selected}
            for fut in as_completed(futs):
                spec = futs[fut]
                r = fut.result()
                results_map[spec.key] = r
                status = "GREEN" if (r.returncode == 0 and r.failed == 0 and r.errors == 0) else "FAIL"
                print(
                    f"[{status}] {r.key:38s} | {r.head_sha:8s} | pass={r.passed:4d} fail={r.failed:2d} err={r.errors:2d} "
                    f"skip={r.skipped:2d} | rt={r.redteam_passed}/{r.redteam_failed} | {r.elapsed_s:5.1f}s",
                    flush=True,
                )

    ordered = [results_map[s.key] for s in selected if s.key in results_map]
    sync_checks = check_cross_branch_sync()
    findings = parse_findings()
    elapsed = time.monotonic() - t_all
    md = render_markdown(ordered, sync_checks, findings, elapsed)

    print("\n" + md)

    if args.write_md:
        args.write_md.parent.mkdir(parents=True, exist_ok=True)
        args.write_md.write_text(md + "\n", encoding="utf-8", newline="\n")
        print(f"Wrote markdown report to {args.write_md}")

    if args.write_json:
        args.write_json.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "elapsed_s": elapsed,
            "findings": findings,
            "sync_checks": [{"name": n, "ok": ok, "detail": d} for n, ok, d in sync_checks],
            "branches": [r.__dict__ for r in ordered],
        }
        args.write_json.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8", newline="\n")
        print(f"Wrote JSON report to {args.write_json}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())

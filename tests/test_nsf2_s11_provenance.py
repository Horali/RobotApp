"""Red-green tests for S11 role split, chronological provenance, hashes, and no failure-snapshot reuse.

All fixtures are local temp directories or read-only checks on the sibling S11 corpus.
No phone, adb, network, or ignored audit inventory is used at runtime.
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
TOOLS_DIR = ROOT / "tools"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import nichebench
import nsf2_local as nl
import nsf2_replay as nr

APPS = ["instagram", "tiktok", "youtube"]


def _write_ui(path: Path, nodes: list[dict], mtime: float) -> str:
    raw = json.dumps(nodes).encode("utf-8")
    path.write_bytes(raw)
    os.utime(path, (mtime, mtime))
    return hashlib.sha256(raw).hexdigest()


def _node(
    text: str = "",
    desc: str = "",
    rid: str = "",
    bounds: list[int] | None = None,
    *,
    clickable: bool = True,
    selected: bool = False,
) -> dict:
    return {
        "text": text,
        "desc": desc,
        "resource_id": rid,
        "bounds": bounds or [0, 0, 200, 100],
        "enabled": True,
        "clickable": clickable,
        "selected": selected,
        "checked": False,
    }


def _make_mini_s11(root: Path) -> dict[str, dict[str, str]]:
    """Build a hermetic S11 fixture covering all 5 roles, empty dirs, UTF-16 logs, and failure snapshots."""
    root.mkdir(parents=True, exist_ok=True)
    hashes: dict[str, dict[str, str]] = {}
    base = 1797246400.0  # 2026-12-14 18:06:40 WIB

    # 1. ig1 (seed, failure snapshot only)
    ig1 = root / "ig1"
    ig1.mkdir()
    hashes["ig1"] = {
        "fail_instagram_180708.json": _write_ui(
            ig1 / "fail_instagram_180708.json",
            [_node(text="hololive", rid="com.instagram.android:id/action_bar_search_edit_text", bounds=[100, 100, 900, 200])],
            base + 28,
        )
    }

    # 2. yt2 (seed, tap_01 BEFORE fail_youtube_182038, plus VPN outage log and newer db-wal)
    yt2 = root / "yt2"
    yt2.mkdir()
    hashes["yt2"] = {
        "tap_01.json": _write_ui(
            yt2 / "tap_01.json",
            [_node(text="hololive", rid="com.google.android.youtube:id/search_edit_text", bounds=[100, 100, 900, 200])],
            base + 822,
        ),
        "fail_youtube_182038.json": _write_ui(
            yt2 / "fail_youtube_182038.json",
            [
                _node(text="hololive", rid="com.google.android.youtube:id/text", bounds=[100, 300, 800, 380]),
                _node(text="hololive", rid="com.google.android.youtube:id/search_edit_text", bounds=[100, 100, 900, 200]),
            ],
            base + 838,
        ),
    }
    wal = yt2 / "probe.db-wal"
    wal.write_bytes(b"")
    os.utime(wal, (base + 90000, base + 90000))  # post-capture touch must be ignored
    yt2_log = root / "yt2.log"
    yt2_log.write_text("BUILD 18:20\nVPN sfa_alive=false vpn_dropped\n", encoding="utf-8")
    os.utime(yt2_log, (base + 850, base + 850))

    # 3. ig2 (seed, real find_0 -> find_1 -> find_2 search frames)
    ig2 = root / "ig2"
    ig2.mkdir()
    hashes["ig2"] = {
        "find_0.json": _write_ui(
            ig2 / "find_0.json",
            [
                _node(text="hololive", rid="com.instagram.android:id/action_bar_search_edit_text", bounds=[100, 100, 900, 200]),
                _node(text="Accounts", bounds=[300, 240, 480, 310], selected=False),
            ],
            base + 1575,
        ),
        "find_1.json": _write_ui(
            ig2 / "find_1.json",
            [
                _node(text="hololive", rid="com.instagram.android:id/action_bar_search_edit_text", bounds=[100, 100, 900, 200]),
                _node(text="Accounts", bounds=[300, 240, 480, 310], selected=True),
            ],
            base + 1579,
        ),
        "find_2.json": _write_ui(
            ig2 / "find_2.json",
            [
                _node(text="hololive", rid="com.instagram.android:id/action_bar_search_edit_text", bounds=[100, 100, 900, 200]),
                _node(text="Accounts", bounds=[300, 240, 480, 310], selected=True),
                _node(text="No results found", bounds=[200, 500, 800, 560], clickable=False),
            ],
            base + 1582,
        ),
    }

    # 4. igfeed1 (negative_feed)
    igfeed1 = root / "igfeed1"
    igfeed1.mkdir()
    hashes["igfeed1"] = {
        "gate_feed_001.json": _write_ui(
            igfeed1 / "gate_feed_001.json",
            [_node(text="Loading", bounds=[200, 500, 600, 560], clickable=False)],
            base + 2155,
        ),
    }

    # 5. tt-health-baseline (health, EMPTY dir)
    tt_empty = root / "tt-health-baseline"
    tt_empty.mkdir()
    os.utime(tt_empty, (base + 3818, base + 3818))

    # 6. ig-seed-s11b (guard, UTF-16 BOM log)
    ig_guard = root / "ig-seed-s11b"
    ig_guard.mkdir()
    hashes["ig-seed-s11b"] = {
        "pre-guard-mismatch.json": _write_ui(
            ig_guard / "pre-guard-mismatch.json",
            [
                _node(text="horalixscripts8", rid="com.instagram.android:id/action_bar_title", bounds=[100, 100, 600, 200], clickable=False),
                _node(desc="Profile", rid="com.instagram.android:id/profile_tab", bounds=[800, 2300, 1000, 2440], selected=True),
            ],
            base + 6683,
        ),
    }
    ig_guard_log = root / "ig-seed-s11b.run.log"
    ig_guard_log.write_bytes("BUILD 19:57\nACCOUNT_GUARD ok\n".encode("utf-16"))
    os.utime(ig_guard_log, (base + 6685, base + 6685))

    # 7. ig-feed-s11b (feed)
    ig_feed = root / "ig-feed-s11b"
    ig_feed.mkdir()
    hashes["ig-feed-s11b"] = {
        "read-001.json": _write_ui(
            ig_feed / "read-001.json",
            [_node(text="Loading", bounds=[200, 500, 600, 560], clickable=False)],
            base + 7937,
        ),
    }

    # 8. tt-health-ocr-s11d (health, EMPTY dir + VPN drop log)
    tt_vpn = root / "tt-health-ocr-s11d"
    tt_vpn.mkdir()
    os.utime(tt_vpn, (base + 10507, base + 10507))
    tt_vpn_log = root / "tt-health-ocr-s11d.run.log"
    tt_vpn_log.write_text("BUILD 21:01\nVPN vpn not ready\n", encoding="utf-8")
    os.utime(tt_vpn_log, (base + 10508, base + 10508))

    # 9. yt-seed-s11e (seed, yt-after-filter BEFORE search-failed)
    yt_e = root / "yt-seed-s11e"
    yt_e.mkdir()
    hashes["yt-seed-s11e"] = {
        "yt-you-tab.json": _write_ui(
            yt_e / "yt-you-tab.json",
            [_node(text="You", bounds=[800, 2300, 1000, 2440], selected=True)],
            base + 12135,
        ),
        "yt-after-filter.json": _write_ui(
            yt_e / "yt-after-filter.json",
            [_node(desc="More options", bounds=[960, 100, 1060, 200])],
            base + 12176,
        ),
        "search-failed.json": _write_ui(
            yt_e / "search-failed.json",
            [_node(desc="More options", bounds=[960, 100, 1060, 200])],
            base + 12205,
        ),
        "event-seed_phase_done.json": _write_ui(
            yt_e / "event-seed_phase_done.json",
            [_node(desc="More options", bounds=[960, 100, 1060, 200])],
            base + 12206,
        ),
    }

    # 10. yt-seed-s11f (seed, NO UI frames)
    yt_f = root / "yt-seed-s11f"
    yt_f.mkdir()
    os.utime(yt_f, (base + 13438, base + 13438))

    return hashes


def test_role_counts_split_nonseed_roles_accurately_and_preserve_all_rows(tmp_path):
    """Non-seed roles (guard, feed, negative_feed, health) must never be lumped into gate_guard_total."""
    s11 = tmp_path / "s11"
    _make_mini_s11(s11)
    report = nr.run_nsf2_offline(
        APPS,
        niche_dir=tmp_path / "no_niche",
        main_nichebench_dir=tmp_path / "no_main",
        s11_dir=s11,
        sample_feed=20,
        include_legacy=False,
    )
    # Every mapped S11 case (27) is preserved, including empty and missing dirs.
    s11_cases = [c for c in report["cases"] if c["source"] == "s11"]
    assert len(s11_cases) == 27

    # Role counts must be split cleanly into 10 seed, 5 guard, 3 feed, 2 negative_feed, 7 health.
    s11_roles = report["s11_provenance"]["roles"]
    assert s11_roles["seed"]["total"] == 10
    assert s11_roles["guard"]["total"] == 5
    assert s11_roles["feed"]["total"] == 3
    assert s11_roles["negative_feed"]["total"] == 2
    assert s11_roles["health"]["total"] == 7

    # gate_guard_total across apps must count ONLY guard (5), NOT all 17 non-seed cases.
    s11_by_app = report["by_source"]["s11"]
    assert sum(s11_by_app[a]["gate_guard_total"] for a in APPS) == 5
    assert s11_by_app["instagram"]["roles"]["guard"]["total"] == 2
    assert s11_by_app["instagram"]["roles"]["feed"]["total"] == 3
    assert s11_by_app["instagram"]["roles"]["negative_feed"]["total"] == 2
    assert s11_by_app["tiktok"]["roles"]["health"]["total"] == 7
    assert s11_by_app["tiktok"]["gate_guard_total"] == 0
    assert s11_by_app["youtube"]["roles"]["guard"]["total"] == 3


def test_chronological_order_provenance_hashes_and_no_failure_snapshot_reuse(tmp_path):
    """S11 replay uses real capture mtimes, records SHA-256 hashes, and never reuses failure snapshots."""
    s11 = tmp_path / "s11"
    hashes = _make_mini_s11(s11)
    report = nr.run_nsf2_offline(
        APPS,
        niche_dir=tmp_path / "no_niche",
        main_nichebench_dir=tmp_path / "no_main",
        s11_dir=s11,
        sample_feed=20,
        include_legacy=False,
    )
    s11_cases = [c for c in report["cases"] if c["source"] == "s11"]
    by_dir = {c["provenance"]["dir"]: c for c in s11_cases}

    # Chronological order of the 10 present directories must follow real capture mtimes,
    # ignoring post-capture probe.db-wal touches.
    present_order = [c["provenance"]["dir"] for c in s11_cases if not c["provenance"]["missing_dir"]]
    assert present_order == [
        "ig1",
        "yt2",
        "ig2",
        "igfeed1",
        "tt-health-baseline",
        "ig-seed-s11b",
        "ig-feed-s11b",
        "tt-health-ocr-s11d",
        "yt-seed-s11e",
        "yt-seed-s11f",
    ]

    # yt2: tap_01 precedes fail_youtube_182038; failure snapshot is NEVER reused as initial results.
    yt2 = by_dir["yt2"]
    assert yt2["passed"] is False
    assert yt2["vpn_drops"] == 1
    assert [f["name"] for f in yt2["provenance"]["frames"]] == ["tap_01.json", "fail_youtube_182038.json"]
    assert yt2["provenance"]["frames"][0]["sha256"] == hashes["yt2"]["tap_01.json"]
    assert yt2["provenance"]["frames"][1]["sha256"] == hashes["yt2"]["fail_youtube_182038.json"]
    assert yt2["provenance"]["frames"][1]["is_failure_snapshot"] is True
    assert yt2["provenance"]["failure_snapshots_reused_as_results"] == []
    assert yt2["provenance"]["observed_edges"] == [
        {
            "from": "tap_01.json",
            "to": "fail_youtube_182038.json",
            "from_sha256": hashes["yt2"]["tap_01.json"],
            "to_sha256": hashes["yt2"]["fail_youtube_182038.json"],
            "delta_s": 16.0,
            "kind": "observed",
        }
    ]
    assert yt2["checkpoints"].get("exact_suggestion") is not True

    # yt-seed-s11e: yt-after-filter precedes search-failed; no synthetic filter menu, no reverse jump.
    yt_e = by_dir["yt-seed-s11e"]
    assert yt_e["passed"] is False
    assert [f["name"] for f in yt_e["provenance"]["frames"]] == [
        "yt-you-tab.json",
        "yt-after-filter.json",
        "search-failed.json",
        "event-seed_phase_done.json",
    ]
    assert yt_e["provenance"]["failure_snapshots_reused_as_results"] == []
    assert yt_e["provenance"]["modeled_prefix_steps"] == []
    assert yt_e["evidence_kind"] == "observed"
    assert not any(
        isinstance(step, str) and step.startswith("modeled:yt-")
        for step in (yt_e["checkpoints"].get("frame_route") or [])
    )
    assert all(edge["delta_s"] >= 0 for edge in yt_e["provenance"]["observed_edges"])

    # ig1: failure snapshot only -> never reused as initial results, fails honestly.
    ig1 = by_dir["ig1"]
    assert ig1["passed"] is False
    assert ig1["provenance"]["failure_snapshots_reused_as_results"] == []
    assert ig1["provenance"]["frames"][0]["sha256"] == hashes["ig1"]["fail_instagram_180708.json"]

    # ig2: real find_0 -> find_1 -> find_2 observed edges cleanly separated from modeled prefix.
    ig2 = by_dir["ig2"]
    assert ig2["passed"] is False
    assert ig2["evidence_kind"] == "hybrid"
    assert ig2["provenance"]["has_modeled_prefix"] is True
    assert len(ig2["provenance"]["modeled_prefix_steps"]) > 0
    assert [(e["from"], e["to"]) for e in ig2["provenance"]["observed_edges"]] == [
        ("find_0.json", "find_1.json"),
        ("find_1.json", "find_2.json"),
    ]

    # yt-seed-s11f: 0 UI frames -> no synthetic cold-start frame, fails honestly.
    yt_f = by_dir["yt-seed-s11f"]
    assert yt_f["passed"] is False
    assert yt_f["evidence_kind"] == "observed"
    assert yt_f["provenance"]["has_modeled_prefix"] is False
    assert "cold-start" not in (yt_f["checkpoints"].get("frame_route") or [])

    # UTF-16 BOM log decoded cleanly on ig-seed-s11b.
    ig_b = by_dir["ig-seed-s11b"]
    assert ig_b["provenance"]["logs"][0]["encoding"] == "utf-16"


def test_empty_dirs_and_missing_s11_fail_strict_with_explicit_unavailability(tmp_path, capsys):
    """Empty S11 dirs and missing S11 roots stay visible, fail strict, and invent zero credit."""
    s11 = tmp_path / "s11"
    _make_mini_s11(s11)
    report = nl.run_nsf2_local(
        APPS,
        niche_dir=tmp_path / "no_niche",
        main_nichebench_dir=tmp_path / "no_main",
        s11_dir=s11,
        local_dir=None,
        sample_feed=0,
        include_legacy=False,
    )
    by_dir = {c["provenance"]["dir"]: c for c in report["cases"] if c["source"] == "s11"}
    for empty_name in ("tt-health-baseline", "tt-health-ocr-s11d"):
        row = by_dir[empty_name]
        assert row["passed"] is False
        assert row["provenance"]["empty_dir"] is True
        assert row["provenance"]["ui_frame_count"] == 0
        assert row["metrics"]["available"] is False
        assert row["metrics"]["niche_watches"] == 0
        assert row["recorded"]["available"] is False
    assert by_dir["tt-health-ocr-s11d"]["vpn_drops"] == 1
    assert report["strict"]["exit_code"] == 1
    assert report["strict"]["apps"]["tiktok"]["exit_code"] == 1

    # Missing S11 root via CLI --strict must still exit 1 and mark provenance unavailable.
    code = nichebench.main([
        "--app", "all",
        "--niche-dir", str(tmp_path / "no_niche"),
        "--main-nichebench-dir", str(tmp_path / "no_main"),
        "--s11-dir", str(tmp_path / "missing_s11"),
        "--sample-feed", "0",
        "--no-legacy",
        "--json",
        "--strict",
    ])
    out = capsys.readouterr().out
    assert code == 1
    payload = json.loads(out)
    assert payload["s11_provenance"]["available"] is False
    assert payload["s11_provenance"]["unavailable_reason"] == "s11_dir_missing"
    assert payload["s11_provenance"]["computed_at_runtime"] is True


@pytest.mark.skipif(
    not nr.DEFAULT_S11_DIR.is_dir(),
    reason="sibling S11 capture directory not present",
)
def test_real_s11_corpus_role_distribution_chronology_and_no_failure_reuse(tmp_path):
    """Verify the real 27-folder S11 corpus directly at runtime without reading ignored audit JSON."""
    report = nr.run_nsf2_offline(
        APPS,
        niche_dir=tmp_path / "no_niche",
        main_nichebench_dir=tmp_path / "no_main",
        s11_dir=nr.DEFAULT_S11_DIR,
        sample_feed=20,
        include_legacy=False,
    )
    s11_cases = [c for c in report["cases"] if c["source"] == "s11"]
    assert len(s11_cases) == 27

    roles = report["s11_provenance"]["roles"]
    assert (roles["seed"]["total"], roles["seed"]["pass"]) == (10, 0)
    assert (roles["guard"]["total"], roles["guard"]["pass"]) == (5, 1)
    assert (roles["feed"]["total"], roles["feed"]["pass"]) == (3, 0)
    assert (roles["negative_feed"]["total"], roles["negative_feed"]["pass"]) == (2, 2)
    assert (roles["health"]["total"], roles["health"]["pass"]) == (7, 0)

    # gate_guard counts ONLY true guard cases (5 total, 1 pass), never 17.
    s11_by_app = report["by_source"]["s11"]
    assert sum(s11_by_app[a]["gate_guard_total"] for a in APPS) == 5
    assert sum(s11_by_app[a]["gate_guard_pass"] for a in APPS) == 1

    # Chronological order across all 27 S11 directories.
    order = report["s11_provenance"]["chronology_order"]
    assert len(order) == 27
    assert order[:6] == ["ig1", "yt1", "yt2", "ig2", "igfeed1", "igfeed2"]
    assert order[-3:] == ["yt-seed-s11e", "tt-health-ocr-s11f", "yt-seed-s11f"]

    by_dir = {c["provenance"]["dir"]: c for c in s11_cases}
    assert [f["name"] for f in by_dir["yt2"]["provenance"]["frames"]] == [
        "tap_01.json",
        "fail_youtube_182038.json",
    ]
    assert [f["name"] for f in by_dir["yt-seed-s11e"]["provenance"]["frames"]] == [
        "yt-you-tab.json",
        "yt-you-tab-ocr.json",
        "yt-after-filter.json",
        "yt-after-filter-ocr.json",
        "search-failed.json",
        "event-seed_phase_done.json",
    ]
    assert report["s11_provenance"]["failure_snapshots_reused"] == 0
    assert sorted(report["s11_provenance"]["empty_dirs"]) == ["tt-health-baseline", "tt-health-ocr-s11d"]
    assert sum(c["vpn_drops"] for c in s11_cases) == 5
    assert all(c["metrics"]["available"] is False and c["metrics"]["niche_watches"] == 0 for c in s11_cases)


def test_chronological_s11_screen_blocks_reverse_transitions():
    """ChronologicalS11Screen allows forward edges and rejects backwards-in-time jumps."""
    from robotapp.ui import Element
    from robotapp.warmup.nichebench import CaseResult
    from robotapp.warmup.replay_screen import SimClock

    res = CaseResult("s11_yt2_autocomplete_open", "youtube", "seed")
    frames = {
        "tap_01": [Element(text="hololive", bounds=(0, 0, 200, 100), clickable=True)],
        "fail_youtube_182038": [Element(text="hololive", bounds=(0, 0, 200, 100), clickable=True)],
    }
    screen = nr.ChronologicalS11Screen(
        res, frames, SimClock(), frame_order={"tap_01": 0, "fail_youtube_182038": 1}
    )
    assert screen.search_results == ""
    assert screen.modeled == {}

    screen.show("tap_01", "results_top")
    assert screen.capture == "tap_01"
    # Forward edge allowed
    screen.show("fail_youtube_182038", "results_top")
    assert screen.capture == "fail_youtube_182038"
    # Reverse edge blocked and recorded
    screen.show("tap_01", "results_top")
    assert screen.capture == "fail_youtube_182038"
    assert screen.rejected_chronology_edges == [
        {"from": "fail_youtube_182038", "to": "tap_01", "reason": "reverse_chronology"}
    ]


def test_runtime_code_never_depends_on_ignored_audit_inventory():
    """tools/nsf2_replay.py and tools/nsf2_local.py compute provenance directly from disk."""
    for rel in ("tools/nsf2_replay.py", "tools/nsf2_local.py"):
        text = (ROOT / rel).read_text(encoding="utf-8")
        assert "s11-provenance.json" not in text
        assert "nsf2-audit" not in text

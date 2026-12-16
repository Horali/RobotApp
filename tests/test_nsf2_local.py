"""Offline tests: replay new worktree captures (data/nichebench) alongside the historical roots.

All fixtures are small temporary directories. Nothing here touches a phone, the network or main.
"""

from __future__ import annotations

import json
import shutil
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
_REAL_S11_RUNNER = nr.run_s11_and_legacy_offline
IG_HOME = [
    {"text": "", "desc": "Home", "resource_id": "com.instagram.android:id/feed_tab", "bounds": [0, 2300, 200, 2440],
     "enabled": True, "clickable": True, "selected": True, "checked": False},
]
TT_HOME = [
    {"text": "Home", "desc": "", "resource_id": "com.zhiliaoapp.musically:id/home", "bounds": [0, 2300, 200, 2440],
     "enabled": True, "clickable": True, "selected": True, "checked": False},
]


@pytest.fixture(autouse=True)
def _no_s11_rows(monkeypatch):
    """Keep tests hermetic: a missing S11 root would add its own failing rows to every report."""
    monkeypatch.setattr(
        nr,
        "run_s11_and_legacy_offline",
        lambda apps, s11_dir, sample_feed: {"s11_directories": 0, "cases": []},
    )


def _capture(
    root: Path,
    name: str,
    *,
    kind: str = "seed",
    app: str = "instagram",
    frames: list[dict] | None = None,
    report: bool = True,
    events: bool = True,
    feed_only: bool = False,
) -> Path:
    d = root / name
    d.mkdir(parents=True)
    if frames is not None:
        (d / "screen-0001.json").write_text(json.dumps(frames), encoding="utf-8")
    if report:
        body = {"cases": [{"app": app, "kind": kind}]}
        if feed_only:
            body["feed_only"] = True
        (d / "report.json").write_text(json.dumps(body), encoding="utf-8")
    if events:
        (d / "events.json").write_text("[]", encoding="utf-8")
    return d


def _run(local: Path | None, tmp_path: Path, apps=APPS, **kw):
    return nl.run_nsf2_local(
        apps,
        niche_dir=kw.pop("niche_dir", tmp_path / "no_niche"),
        main_nichebench_dir=kw.pop("main_nichebench_dir", tmp_path / "no_main"),
        s11_dir=kw.pop("s11_dir", tmp_path / "no_s11"),
        local_dir=local,
        sample_feed=0,
        include_legacy=False,
        **kw,
    )


def _local_rows(report):
    return report["coverage"]["local"]["rows"]


def _mixed_local(tmp_path: Path) -> Path:
    local = tmp_path / "local"
    local.mkdir(parents=True)
    _capture(local, "20261215-100000-000001-instagram-full_ig", frames=IG_HOME)
    _capture(local, "20261215-100000-000002-instagram-feed_ig", kind="feed", feed_only=True, frames=IG_HOME)
    _capture(local, "20261215-100000-000003-tiktok-incomplete_tt", app="tiktok", frames=TT_HOME, report=False, events=False)
    (local / "20261215-100000-000004-youtube-empty_yt").mkdir()
    weird = local / "weird_folder"
    weird.mkdir()
    (weird / "notes.txt").write_text("not a capture", encoding="utf-8")
    return local


def test_default_local_root_is_this_worktree_data_nichebench():
    assert nl.DEFAULT_LOCAL_DIR == ROOT / "data" / "nichebench"


def test_all_directory_kinds_are_visible_and_never_invent_seed_success(tmp_path):
    report = _run(_mixed_local(tmp_path), tmp_path)

    by_dir = {row["dir"]: row for row in _local_rows(report)}
    assert {d: r["category"] for d, r in by_dir.items()} == {
        "20261215-100000-000001-instagram-full_ig": "replayed",
        "20261215-100000-000002-instagram-feed_ig": "feed_only",
        "20261215-100000-000003-tiktok-incomplete_tt": "incomplete",
        "20261215-100000-000004-youtube-empty_yt": "empty",
        "weird_folder": "unknown",
    }
    assert by_dir["20261215-100000-000002-instagram-feed_ig"]["passed"] is None
    assert "report.json" in by_dir["20261215-100000-000003-tiktok-incomplete_tt"]["reason"]
    assert by_dir["weird_folder"]["app"] == "unknown"

    # Failing rows stay in cases; feed-only never becomes a case or a seed result.
    cases = {c["name"]: c for c in report["cases"] if c["source"] == "local"}
    assert len(cases) == 4
    assert all(c["passed"] is False for c in cases.values())
    assert not any("feed_ig" in n for n in cases)

    for app in APPS:
        assert report["observed"]["apps"][app]["seed_ok"] == 0
    # only the one full capture is a seed attempt; coverage-only rows add no seed rows or watches
    assert report["observed"]["apps"]["instagram"]["seed_total"] == 1
    assert report["observed"]["apps"]["tiktok"]["seed_total"] == 0
    assert report["observed"]["apps"]["youtube"]["seed_total"] == 0
    for app in APPS:
        assert report["observed"]["apps"][app]["niche_watches"] == 0
    for c in cases.values():
        if c["evidence_kind"] == "coverage":
            assert c["metrics"]["available"] is False
            assert c["metrics"]["niche_watches"] == 0
            assert c["recorded"]["available"] is False

    cov = report["coverage"]["apps"]
    assert cov["instagram"]["replayed"] == 1 and cov["instagram"]["feed_only"] == 1
    assert cov["tiktok"]["incomplete"] == 1
    assert cov["youtube"]["empty"] == 1
    assert cov["unknown"]["unknown"] == 1


def test_per_app_strict_exit_includes_every_failing_row(tmp_path):
    report = _run(_mixed_local(tmp_path), tmp_path)
    strict = report["strict"]
    assert strict["exit_code"] == 1
    assert {a: v["exit_code"] for a, v in strict["apps"].items()} == {
        "instagram": 1, "tiktok": 1, "youtube": 1, "unknown": 1,
    }
    assert strict["apps"]["unknown"]["failed"] == 1

    # feed-only alone cannot fail strict, and cannot pass anything either
    local = tmp_path / "only_feed"
    local.mkdir()
    _capture(local, "20261215-100000-000009-instagram-feed_ig", kind="feed", feed_only=True, frames=IG_HOME)
    clean = _run(local, tmp_path, apps=["instagram"])
    assert clean["strict"]["exit_code"] == 0
    assert clean["strict"]["apps"]["instagram"]["exit_code"] == 0
    assert clean["observed"]["apps"]["instagram"]["seed_total"] == 0
    assert _local_rows(clean)[0]["category"] == "feed_only"


def test_app_filter_hides_other_apps_but_never_unknown_or_broken(tmp_path):
    report = _run(_mixed_local(tmp_path), tmp_path, apps=["instagram"])
    cats = {r["dir"]: r["category"] for r in _local_rows(report)}
    assert "20261215-100000-000003-tiktok-incomplete_tt" not in cats
    assert "20261215-100000-000004-youtube-empty_yt" not in cats
    assert cats["weird_folder"] == "unknown"
    assert report["coverage"]["local"]["skipped_other_app"] == 2


def test_colliding_case_names_stay_distinct_and_nothing_is_dropped(tmp_path):
    niche = tmp_path / "niche"
    niche.mkdir()
    _capture(niche, "20261215-090000-000001-instagram-same", frames=IG_HOME)
    local = tmp_path / "local"
    local.mkdir()
    _capture(local, "20261215-100000-000001-instagram-same", frames=IG_HOME)
    _capture(local, "20261215-110000-000002-instagram-same", frames=IG_HOME)

    report = _run(local, tmp_path, apps=["instagram"], niche_dir=niche)
    names = [c["name"] for c in report["cases"]]
    assert len(names) == len(set(names)) == 3
    assert "niche_instagram_same" in names
    local_names = [c["name"] for c in report["cases"] if c["source"] == "local"]
    assert len(local_names) == 2
    run_ids = [r["run_id"] for r in _local_rows(report)]
    assert len(run_ids) == len(set(run_ids)) == 2
    assert report["sources"]["niche"]["selected"] == 1
    assert report["sources"]["local"]["selected"] == 2
    assert report["observed"]["apps"]["instagram"]["seed_total"] == 3


def test_dedup_only_identical_paths(tmp_path):
    shared = tmp_path / "shared"
    shared.mkdir()
    _capture(shared, "20261215-100000-000001-instagram-same", frames=IG_HOME)
    # the same root passed twice is one root, not two
    same_root = _run(shared, tmp_path, apps=["instagram"], niche_dir=shared)
    assert same_root["sources"]["niche"]["selected"] == 1
    assert same_root["sources"]["local"]["deduped_root"] == "niche"
    assert same_root["sources"]["local"]["selected"] == 0
    assert _local_rows(same_root) == []
    assert len([c for c in same_root["cases"] if c["app"] == "instagram"]) == 1

    # a different root holding an identically named (even identical content) folder is NOT deduped
    twin = tmp_path / "twin"
    twin.mkdir()
    _capture(twin, "20261215-100000-000001-instagram-same", frames=IG_HOME)
    both = _run(twin, tmp_path, apps=["instagram"], niche_dir=shared)
    assert both["sources"]["niche"]["selected"] == 1
    assert both["sources"]["local"]["selected"] == 1
    assert both["coverage"]["local"]["deduped"] == []
    assert len([c for c in both["cases"] if c["app"] == "instagram"]) == 2


def test_run_ids_and_coverage_ids_are_deterministic(tmp_path):
    a = _run(_mixed_local(tmp_path / "a"), tmp_path / "a")
    b = _run(_mixed_local(tmp_path / "b"), tmp_path / "b")
    ids_a = [(r["dir"], r["run_id"]) for r in _local_rows(a)]
    ids_b = [(r["dir"], r["run_id"]) for r in _local_rows(b)]
    assert ids_a == ids_b
    assert all(r["run_id"].startswith(f"nsf2-local-{r['app']}-") for r in _local_rows(a))
    assert a["coverage"]["coverage_id"] == b["coverage"]["coverage_id"]
    for app in a["coverage"]["apps"]:
        assert a["coverage"]["apps"][app]["coverage_id"] == b["coverage"]["apps"][app]["coverage_id"]

    # new evidence in a capture changes that run id and the coverage id
    (tmp_path / "b" / "local" / "20261215-100000-000001-instagram-full_ig" / "screen-0002.json").write_text(
        json.dumps(IG_HOME), encoding="utf-8"
    )
    c = _run(tmp_path / "b" / "local", tmp_path / "b")
    assert c["coverage"]["coverage_id"] != a["coverage"]["coverage_id"]
    assert c["coverage"]["apps"]["tiktok"]["coverage_id"] == a["coverage"]["apps"]["tiktok"]["coverage_id"]


def test_playback_evidence_is_associated_and_only_verified_rows_are_noted(tmp_path):
    local = tmp_path / "local"
    local.mkdir()
    d = _capture(local, "20261215-100000-000001-instagram-pe", frames=IG_HOME)
    (d / "playback_evidence.json").write_text(json.dumps({
        "app": "instagram",
        "feed_only": False,
        "metric_events": [{"kind": "search"}] * 3 + [{"kind": "watch", "is_niche": True}] * 5,
        "evidence": [
            {"t": "search_reserved", "query": "hololive"},
            {"t": "playback_proof", "video_id": "v1", "verified": True},
            {"t": "playback_proof", "video_id": "v2", "verified": False},
            {"t": "playback_proof", "video_id": "v3"},
            {"t": "legacy_event", "verified": True},
        ],
        "nsf2_metrics": {"niche_watches": 99, "searches": 1, "niche_watches_per_search": 99.0},
    }), encoding="utf-8")
    plain = _capture(local, "20261215-100000-000002-instagram-nope", frames=IG_HOME)

    report = _run(local, tmp_path, apps=["instagram"])
    rows = {r["dir"]: r for r in _local_rows(report)}
    pe = rows[d.name]["playback_evidence"]
    assert pe["present"] is True and pe["readable"] is True
    assert pe["verified_proofs"] == 1
    assert pe["unverified_ignored"] == 2
    assert pe["counted_in_metrics"] is False
    assert rows[plain.name]["playback_evidence"]["present"] is False

    # replay metrics never take the file's own numbers
    case = next(c for c in report["cases"] if c["source"] == "local" and "_pe" in c["name"])
    assert case["metrics"]["niche_watches"] == 0
    assert report["observed"]["apps"]["instagram"]["niche_watches"] == 0
    assert report["coverage"]["apps"]["instagram"]["verified_playback_proofs"] == 1


def test_playback_evidence_for_another_app_or_unreadable_counts_nothing(tmp_path):
    local = tmp_path / "local"
    local.mkdir()
    a = _capture(local, "20261215-100000-000001-instagram-wrong", frames=IG_HOME)
    (a / "playback_evidence.json").write_text(json.dumps({
        "app": "tiktok", "evidence": [{"t": "playback_proof", "verified": True}],
    }), encoding="utf-8")
    b = _capture(local, "20261215-100000-000002-instagram-bad", frames=IG_HOME)
    (b / "playback_evidence.json").write_text("{not json", encoding="utf-8")
    rows = {r["dir"]: r["playback_evidence"] for r in _local_rows(_run(local, tmp_path, apps=["instagram"]))}
    assert rows[a.name]["verified_proofs"] == 0 and rows[a.name]["app_mismatch"] is True
    assert rows[b.name]["present"] is True and rows[b.name]["readable"] is False
    assert rows[b.name]["verified_proofs"] == 0


def test_missing_or_empty_local_root_is_not_a_failure(tmp_path):
    missing = _run(tmp_path / "nope", tmp_path)
    assert missing["coverage"]["local"]["missing_dir"] is True
    assert missing["strict"]["exit_code"] == 0
    empty_root = tmp_path / "empty"
    empty_root.mkdir()
    assert _run(empty_root, tmp_path)["coverage"]["local"]["found_dirs"] == 0
    off = _run(None, tmp_path)
    assert off["coverage"]["local"]["enabled"] is False
    assert off["sources"]["local"]["selected"] == 0


def test_hermetic_root_resolution_rules(tmp_path, monkeypatch):
    monkeypatch.setattr(nl, "DEFAULT_LOCAL_DIR", tmp_path / "default_local")
    d = nl.resolve_roots(None, None, None, None, no_local=False)
    assert d["local_dir"] == tmp_path / "default_local"
    assert d["niche_dir"] == nr.DEFAULT_NICHE_DIR
    assert d["main_nichebench_dir"] == nr.DEFAULT_MAIN_NICHEBENCH_DIR
    assert d["s11_dir"] == nr.DEFAULT_S11_DIR
    # any explicit historical root keeps the run hermetic: no implicit local root
    for kw in ({"niche_dir": tmp_path / "x"}, {"main_nichebench_dir": tmp_path / "x"}, {"s11_dir": tmp_path / "x"}):
        args = {"niche_dir": None, "main_nichebench_dir": None, "s11_dir": None, "local_dir": None, "no_local": False, **kw}
        assert nl.resolve_roots(**args)["local_dir"] is None
    # an explicit local root always wins; --no-local always turns it off
    assert nl.resolve_roots(tmp_path / "x", None, None, tmp_path / "l", False)["local_dir"] == tmp_path / "l"
    assert nl.resolve_roots(None, None, None, None, True)["local_dir"] is None


def _cli(argv, capsys):
    code = nichebench.main(argv)
    out = capsys.readouterr().out
    return code, out


def test_cli_replays_local_and_historical_roots_together(tmp_path, capsys):
    niche = tmp_path / "niche"
    niche.mkdir()
    _capture(niche, "20261215-090000-000001-instagram-hist", frames=IG_HOME)
    local = _mixed_local(tmp_path)
    argv = [
        "--app", "ig", "--niche-dir", str(niche),
        "--main-nichebench-dir", str(tmp_path / "no_main"), "--s11-dir", str(tmp_path / "no_s11"),
        "--local-dir", str(local), "--sample-feed", "0", "--no-legacy", "--json", "--strict",
    ]
    code, out = _cli(argv, capsys)
    data = json.loads(out)
    assert code == 1
    assert data["sources"]["niche"]["selected"] == 1
    assert data["sources"]["local"]["selected"] == 1
    assert data["observed"]["apps"]["instagram"]["seed_total"] == 2  # historical + local full, no feed-only
    cats = sorted(r["category"] for r in data["coverage"]["local"]["rows"])
    assert cats == ["feed_only", "replayed", "unknown"]
    assert data["strict"]["apps"]["instagram"]["exit_code"] == 1

    text_code, text = _cli(argv[:-2], capsys)
    assert text_code == 0  # no --strict
    assert "LOCAL COVERAGE" in text and "feed_only" in text and "nsf2-local-instagram-" in text


def test_cli_explicit_overrides_stay_hermetic_without_local_dir(tmp_path, capsys, monkeypatch):
    local = _mixed_local(tmp_path)
    monkeypatch.setattr(nl, "DEFAULT_LOCAL_DIR", local)
    monkeypatch.setattr(nr, "DEFAULT_MAIN_NICHEBENCH_DIR", tmp_path / "no_main")
    monkeypatch.setattr(nr, "DEFAULT_S11_DIR", tmp_path / "no_s11")
    base = ["--app", "all", "--sample-feed", "0", "--no-legacy", "--json"]

    _, out = _cli([*base, "--niche-dir", str(tmp_path / "no_niche")], capsys)
    data = json.loads(out)
    assert data["coverage"]["local"]["enabled"] is False
    assert not [c for c in data["cases"] if c["source"] == "local"]

    # no override at all: the default local root is replayed, with the historical defaults
    monkeypatch.setattr(nr, "DEFAULT_NICHE_DIR", tmp_path / "no_niche")
    _, out = _cli(base, capsys)
    data = json.loads(out)
    assert data["coverage"]["local"]["enabled"] is True
    assert data["sources"]["local"]["selected"] == 1
    assert len([c for c in data["cases"] if c["source"] == "local"]) == 4

    _, out = _cli([*base, "--no-local"], capsys)
    assert json.loads(out)["coverage"]["local"]["enabled"] is False


def test_cli_rejects_conflicting_local_flags_and_keeps_old_option_checks(tmp_path, capsys):
    with pytest.raises(SystemExit) as exc:
        nichebench.main(["--no-local", "--local-dir", str(tmp_path)])
    assert exc.value.code == 2
    with pytest.raises(SystemExit) as exc:
        nichebench.main(["--sample-feed", "21"])
    assert exc.value.code == 2
    capsys.readouterr()


def test_live_command_forwarding_is_untouched(monkeypatch):
    seen = {}
    monkeypatch.setattr(nichebench, "legacy_main", lambda argv: seen.setdefault("argv", list(argv)) and 7)
    argv = ["--live", "--app", "ig", "--local-dir", "ignored", "--no-local"]
    assert nichebench.main(argv) == 7
    assert seen["argv"] == argv


@pytest.mark.skipif(
    not (nr.DEFAULT_NICHE_DIR.is_dir() and nr.DEFAULT_MAIN_NICHEBENCH_DIR.is_dir()),
    reason="sibling live capture directories not present",
)
def test_real_historical_defaults_still_replay_with_an_empty_local_root(tmp_path, monkeypatch):
    monkeypatch.setattr(nr, "run_s11_and_legacy_offline", _REAL_S11_RUNNER)
    empty_local = tmp_path / "local"
    empty_local.mkdir()
    base = nr.run_nsf2_offline(APPS, sample_feed=0, include_legacy=True)
    merged = nl.run_nsf2_local(APPS, local_dir=empty_local, sample_feed=0, include_legacy=True)
    assert merged["sources"]["niche"]["selected"] == base["sources"]["niche"]["selected"] == 17
    assert merged["sources"]["main_nichebench"]["selected"] == 2
    assert merged["sources"]["legacy"]["selected"] == base["sources"]["legacy"]["selected"]
    assert merged["sources"]["s11"]["selected"] == base["sources"]["s11"]["selected"]
    assert [(c["name"], c["passed"]) for c in merged["cases"]] == [(c["name"], c["passed"]) for c in base["cases"]]
    assert merged["recorded"]["total_cases"] == base["recorded"]["total_cases"] == 19
    # seed_time already varies by a few 0.1 s between two plain replays (existing behavior), so skip it
    def stable(apps):
        return {a: {k: v for k, v in row.items() if k != "seed_time"} for a, row in apps.items()}

    assert stable(merged["observed"]["apps"]) == stable(base["observed"]["apps"])


@pytest.mark.skipif(
    not (nr.DEFAULT_NICHE_DIR / "20261215-034631-010846-instagram-r3_ig").is_dir(),
    reason="sibling live capture directories not present",
)
def test_a_real_passing_capture_copied_locally_replays_like_history(tmp_path):
    src = nr.DEFAULT_NICHE_DIR / "20261215-034631-010846-instagram-r3_ig"
    local = tmp_path / "local"
    local.mkdir()
    shutil.copytree(src, local / src.name)
    report = _run(local, tmp_path, apps=["instagram"])
    hist = nr.replay_probe_capture(src, "niche", sample_feed=0)
    row = _local_rows(report)[0]
    assert row["category"] == "replayed"
    assert row["passed"] is hist["passed"]
    assert report["observed"]["apps"]["instagram"]["seed_ok"] == int(hist["passed"])

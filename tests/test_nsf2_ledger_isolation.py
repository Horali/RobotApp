"""Offline regression tests isolating fake probe ledgers and outputs from live/sentinel paths."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from robotapp.warmup import nichebench as bench
from robotapp.warmup import search_budget
from robotapp.warmup.seed_steer import reserve_live_search
from tests.test_nsf2_probe_controls import _setup_live_fakes


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _block_non_tmp_ledger_io(monkeypatch, tmp_path: Path) -> None:
    root = tmp_path.resolve()

    def _guard_path(path: Path) -> Path:
        resolved = Path(path).resolve()
        if resolved != root and root not in resolved.parents:
            raise AssertionError(f"blocked ledger access outside tmp_path: {resolved}")
        return Path(path)

    orig_load = search_budget._load_entries
    orig_write = search_budget._atomic_write_json

    def _guarded_load(ledger_path: Path):
        return orig_load(_guard_path(ledger_path))

    def _guarded_write(path: Path, payload: dict):
        return orig_write(_guard_path(path), payload)

    monkeypatch.setattr(search_budget, "_load_entries", _guarded_load)
    monkeypatch.setattr(search_budget, "_atomic_write_json", _guarded_write)


def _make_ig_reserve_worker():
    class ReserveWorker:
        package = "com.instagram.android"

        def __init__(self, driver):
            self.driver = driver
            self.spec = driver.spec
            self.poster = SimpleNamespace(
                _open=lambda: None,
                _back_to_feed=lambda: None,
                _handle=lambda: bench.HANDLES["instagram"],
            )

        def _run_seed_phase(self):
            ok, why = reserve_live_search(
                self.driver.phone,
                "instagram",
                "hololive",
                ledger_path=self.driver.search_ledger_path,
                now=self.driver.wall_clock(),
            )
            assert ok, why
            return False

    return ReserveWorker


def test_reproduces_8af1a55_worktree_ledger_leak_only_in_tmp_sentinel_and_fixes_isolation(tmp_path, monkeypatch):
    _block_non_tmp_ledger_io(monkeypatch, tmp_path)

    sentinel_shared = tmp_path / "sentinel_main_data"
    sentinel_wt = tmp_path / "sentinel_wt_data"
    sentinel_shared.mkdir(parents=True, exist_ok=True)
    sentinel_wt.mkdir(parents=True, exist_ok=True)
    (sentinel_shared / "status.json").write_text(json.dumps({"state": "idle"}), encoding="utf-8")

    # Point module globals to temporary sentinels so real repo data/ is never touched.
    monkeypatch.setattr(bench, "SHARED_DATA", sentinel_shared)
    monkeypatch.setattr(bench, "WORKTREE_DATA", sentinel_wt)

    t_1400 = datetime(2026, 12, 15, 14, 0, tzinfo=bench.WIB)
    t_1420 = datetime(2026, 12, 15, 14, 20, tzinfo=bench.WIB)
    worker_cls = _make_ig_reserve_worker()

    # RED: replicate the 8af1a55 fixture bug where _setup_live_fakes monkeypatched
    # SHARED_DATA to tmp_path but left WORKTREE_DATA pointing at the worktree sentinel.
    isolated_shared = tmp_path / "isolated_main_data"
    isolated_wt = tmp_path / "isolated_wt_data"
    _setup_live_fakes(
        monkeypatch,
        tmp_path / "red_run",
        main_dir=isolated_shared,
        wt_dir=isolated_wt,
        worker_cls=worker_cls,
    )
    monkeypatch.setattr(bench, "WORKTREE_DATA", sentinel_wt)

    bench.run_live(
        "instagram", minutes=10.0, sample_feed=0, label="leak1400",
        out_dir=tmp_path / "out_red", allow_writes=False, vtubers_build_probe=True,
        now=lambda: t_1400,
    )
    bench.run_live(
        "instagram", minutes=10.0, sample_feed=0, label="leak1420",
        out_dir=tmp_path / "out_red", allow_writes=False, vtubers_build_probe=True,
        now=lambda: t_1420,
    )

    leaked_ledger = sentinel_wt / "sst-tmp" / "live_search_ledger.json"
    assert leaked_ledger.is_file()
    leaked_entries = json.loads(leaked_ledger.read_text(encoding="utf-8"))["entries"]
    assert [(e["ts"], e["app"], e["query"], e["mode"], e["ok"]) for e in leaked_entries] == [
        ("2026-12-15T14:00:00+07:00", "instagram", "hololive", "attempt", False),
        ("2026-12-15T14:20:00+07:00", "instagram", "hololive", "attempt", False),
    ]
    assert not (isolated_wt / "sst-tmp" / "live_search_ledger.json").exists()

    # GREEN: with both SHARED_DATA and WORKTREE_DATA isolated via _setup_live_fakes,
    # sentinel ledgers remain byte-identical and writes stay inside isolated_wt.
    sentinel_shared_ledger = sentinel_shared / "sst-tmp" / "live_search_ledger.json"
    sentinel_shared_ledger.parent.mkdir(parents=True, exist_ok=True)
    sentinel_shared_ledger.write_text(json.dumps({"entries": []}), encoding="utf-8")
    before_shared_hash = _sha256(sentinel_shared_ledger)
    before_wt_hash = _sha256(leaked_ledger)

    _setup_live_fakes(
        monkeypatch,
        tmp_path / "green_run",
        main_dir=isolated_shared,
        wt_dir=isolated_wt,
        worker_cls=worker_cls,
    )
    out_green = tmp_path / "out_green"
    bench.run_live(
        "instagram", minutes=10.0, sample_feed=0, label="safe1400",
        out_dir=out_green, allow_writes=False, vtubers_build_probe=True,
        now=lambda: t_1400,
    )
    bench.run_live(
        "instagram", minutes=10.0, sample_feed=0, label="safe1420",
        out_dir=out_green, allow_writes=False, vtubers_build_probe=True,
        now=lambda: t_1420,
    )

    assert _sha256(sentinel_shared_ledger) == before_shared_hash
    assert _sha256(leaked_ledger) == before_wt_hash

    isolated_ledger = isolated_wt / "sst-tmp" / "live_search_ledger.json"
    assert isolated_ledger.is_file()
    isolated_entries = json.loads(isolated_ledger.read_text(encoding="utf-8"))["entries"]
    assert [(e["ts"], e["app"], e["query"], e["mode"], e["ok"]) for e in isolated_entries] == [
        ("2026-12-15T14:00:00+07:00", "instagram", "hololive", "attempt", False),
        ("2026-12-15T14:20:00+07:00", "instagram", "hololive", "attempt", False),
    ]
    assert len(list(out_green.glob("*-instagram-safe*"))) == 2
    assert not list(sentinel_shared.glob("*-instagram-*"))
    assert not list(sentinel_wt.glob("*-instagram-*"))

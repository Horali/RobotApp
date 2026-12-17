"""Tests for Bug #10: CLI JSON/caption file loaders accept UTF-8 BOM files written by Windows PowerShell 5.1."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from robotapp import cli
from robotapp.config import Settings
from robotapp.sitting import Sitting
from robotapp.warmup.base import WarmupSpec


def test_cli_sitting_and_warmup_accept_utf8_bom_json(tmp_path: Path, monkeypatch) -> None:
    settings = Settings(data_dir=tmp_path)
    # Write a sitting JSON WITH a UTF-8 BOM (exact output of PowerShell 5.1 Set-Content -Encoding UTF8)
    sitting_path = tmp_path / "bom.sitting.json"
    sitting_payload = {
        "proto": 1,
        "job_id": "bom-test-sitting",
        "brand": "vtubers Clips",
        "user": 11,
        "posts": [],
    }
    sitting_path.write_bytes(b"\xef\xbb\xbf" + json.dumps(sitting_payload).encode("utf-8"))

    seen_sittings: list[object] = []

    class _StopSitting(Exception):
        pass

    orig_sitting_from_json = Sitting.from_json

    def _capture_sitting(body):
        s = orig_sitting_from_json(body)
        seen_sittings.append(s)
        raise _StopSitting()

    monkeypatch.setattr(Sitting, "from_json", classmethod(lambda cls, body: _capture_sitting(body)))
    try:
        cli.cmd_sitting(argparse.Namespace(file=str(sitting_path), dry_run=True, fake=True), settings)
    except _StopSitting:
        pass
    assert len(seen_sittings) == 1
    assert getattr(seen_sittings[0], "job_id") == "bom-test-sitting"

    # Verify cmd_warmup parses a BOM JSON cleanly too (stop right after WarmupSpec.from_dict via monkeypatch)
    warmup_path = tmp_path / "bom.warmup.json"
    warmup_payload = {
        "proto": 1,
        "job_id": "bom-test-warmup",
        "brand": "vtubers Clips",
        "brand_id": "a3fbbea9b9fb493bb1473577aa94ad95",
        "user": 11,
        "proxy_id": "p1",
        "profile_id": "prof-tt",
        "platform": "tiktok",
        "day_index": 1,
        "targets": {"watch_time_s": 0},
        "caps": {"test_brand": True},
    }
    warmup_path.write_bytes(b"\xef\xbb\xbf" + json.dumps(warmup_payload).encode("utf-8"))

    seen_specs: list[object] = []

    class _StopAfterParse(Exception):
        pass

    orig_from_json = WarmupSpec.from_json

    def _capture(body, **kw):
        spec = orig_from_json(body, **kw)
        seen_specs.append(spec)
        raise _StopAfterParse()

    monkeypatch.setattr(WarmupSpec, "from_json", classmethod(lambda cls, body, **kw: _capture(body, **kw)))
    try:
        cli.cmd_warmup(argparse.Namespace(file=str(warmup_path), fake=True, as_day=2), settings)
    except _StopAfterParse:
        pass
    assert len(seen_specs) == 1
    assert getattr(seen_specs[0], "job_id") == "bom-test-warmup"
    assert getattr(seen_specs[0], "day_index") == 2

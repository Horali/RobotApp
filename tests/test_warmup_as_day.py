"""Tests for `robot warmup --as-day N` gated strictly on `caps.test_brand=true`."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from robotapp.cli import EXIT_ERROR, EXIT_OK, main
from robotapp.warmup.base import (
    BRAND_FILES_DIR_ENV,
    VTUBERS_BRAND_ID,
    brand_has_test_brand_cap,
)


def _spec_payload(brand_id: str, *, platform: str = "tiktok", user: int = 11, day_index: int = 3) -> dict:
    return {
        "proto": 1,
        "job_id": f"asday-{platform}-{brand_id[:8]}",
        "brand": "test",
        "brand_id": brand_id,
        "user": user,
        "proxy_id": "proxy-1",
        "profile_id": "prof-1",
        "platform": platform,
        "account_handle": "vtubersclips70",
        "day_index": day_index,
        "plan_version": "3.1.0",
        "targets": {
            "watch_time_s": 0,
            "likes": 6,
            "follows": 3,
            "saves": 2,
            "comments": 1,
            "off_niche": 0,
        },
    }


def test_brand_has_test_brand_cap_enforces_brand_file_and_blocks_real_brands(tmp_path: Path) -> None:
    brands_dir = tmp_path / "brands"
    brands_dir.mkdir()
    (brands_dir / f"{VTUBERS_BRAND_ID}.json").write_text(
        json.dumps({"brand_id": VTUBERS_BRAND_ID, "caps": {"test_brand": True}}),
        encoding="utf-8",
    )
    speed_id = "a271b3cbb90546c8af2c937323f58977"
    (brands_dir / f"{speed_id}.json").write_text(
        json.dumps({"brand_id": speed_id, "caps": {"test_brand": False}}),
        encoding="utf-8",
    )
    gta6_id = "a71775cde9e44208b00c71b2be00fdce"
    (brands_dir / f"{gta6_id}.json").write_text(
        json.dumps({"brand_id": gta6_id, "caps": {"test_brand": True}}),
        encoding="utf-8",
    )

    assert brand_has_test_brand_cap(VTUBERS_BRAND_ID, brand_files_dir=brands_dir) is True
    assert brand_has_test_brand_cap(speed_id, brand_files_dir=brands_dir, spec_caps={"test_brand": True}) is False
    assert brand_has_test_brand_cap(gta6_id, brand_files_dir=brands_dir, spec_caps={"test_brand": True}) is False
    assert brand_has_test_brand_cap("unknown-brand", brand_files_dir=brands_dir, spec_caps={"test_brand": True}) is False


def test_cli_warmup_as_day_rejects_non_test_brand(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys) -> None:
    brands_dir = tmp_path / "brands"
    brands_dir.mkdir()
    speed_id = "a271b3cbb90546c8af2c937323f58977"
    (brands_dir / f"{speed_id}.json").write_text(
        json.dumps({"brand_id": speed_id, "caps": {"test_brand": False}}),
        encoding="utf-8",
    )
    monkeypatch.setenv(BRAND_FILES_DIR_ENV, str(brands_dir))
    monkeypatch.setenv("ROBOTAPP_DATA", str(tmp_path / "data"))
    monkeypatch.setenv("ROBOTAPP_BUILD_MODE", "1")
    spec_file = tmp_path / "spec.json"
    body = _spec_payload(speed_id, user=10, day_index=3)
    body["caps"] = {"test_brand": True}  # spoofed in spec JSON must NOT bypass brand file
    spec_file.write_text(json.dumps(body), encoding="utf-8")

    code = main(["--fake", "warmup", "--file", str(spec_file), "--as-day", "1"])
    assert code == EXIT_ERROR
    out = capsys.readouterr().out
    assert "caps.test_brand=true" in out


def test_cli_warmup_as_day_allows_test_brand_and_applies_day_clamps(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    brands_dir = tmp_path / "brands"
    brands_dir.mkdir()
    (brands_dir / f"{VTUBERS_BRAND_ID}.json").write_text(
        json.dumps({"brand_id": VTUBERS_BRAND_ID, "caps": {"test_brand": True}}),
        encoding="utf-8",
    )
    monkeypatch.setenv(BRAND_FILES_DIR_ENV, str(brands_dir))
    monkeypatch.setenv("ROBOTAPP_DATA", str(tmp_path / "data"))
    monkeypatch.setenv("ROBOTAPP_BUILD_MODE", "1")
    spec_file = tmp_path / "spec.json"
    spec_file.write_text(json.dumps(_spec_payload(VTUBERS_BRAND_ID, day_index=4)), encoding="utf-8")

    code = main(["--fake", "warmup", "--file", str(spec_file), "--as-day", "1"])
    assert code == EXIT_OK
    events = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.strip().startswith("{")]
    override_ev = [e for e in events if e.get("name") == "as_day_override"]
    assert override_ev and override_ev[0]["day_index"] == 1
    done_ev = [e for e in events if e.get("t") == "warmup_done"]
    assert done_ev and done_ev[0]["outcome"] == "done"


def test_cli_warmup_as_day_rejects_day_below_one(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ROBOTAPP_DATA", str(tmp_path / "data"))
    monkeypatch.setenv("ROBOTAPP_BUILD_MODE", "1")
    spec_file = tmp_path / "spec.json"
    spec_file.write_text(json.dumps(_spec_payload(VTUBERS_BRAND_ID, day_index=2)), encoding="utf-8")
    assert main(["--fake", "warmup", "--file", str(spec_file), "--as-day", "0"]) == EXIT_ERROR

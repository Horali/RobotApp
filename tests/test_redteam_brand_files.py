"""Adversarial red-team tests for RobotApp brand files (RT-001, RT-003..RT-007)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from robotapp.errors import RobotError
from robotapp.fake import FakePhone, fake_warmup_guard
from robotapp.recovery_flags import RecoveryFlag
from robotapp.sitting import Sitting
from robotapp.warmup import brand_files as bf
from robotapp.warmup import creators
from robotapp.warmup.base import WarmupSessionDriver, WarmupSpec
from robotapp.warmup.fake_screen import FakeWarmupScreen

REPO_ROOT = Path(__file__).resolve().parents[1]
BRANDS_DIR = REPO_ROOT / "presets" / "brands"
GTA6_ID = "a71775cde9e44208b00c71b2be00fdce"


def _sample_doc(brand_id: str = "rt_sample_brand", name: str = "Sample Clips", **overrides) -> dict:
    kwargs = dict(
        brand_id=brand_id,
        name=name,
        topic="Cooking",
        keywords=["pasta", "carbonara"],
        search_queries=["homemade carbonara"],
        platforms=["tiktok", "instagram", "youtube"],
        device_mode="laptop",
    )
    kwargs.update(overrides)
    return bf.build_brand_data(**kwargs)


# ---------------------------------------------------------------------------
# RT-001: Corrupt / non-dict / invalid-UTF8 brand JSON resilience
# ---------------------------------------------------------------------------

def test_rt001_load_brand_file_catches_invalid_utf8_and_non_dict(tmp_path: Path) -> None:
    bad_utf8 = tmp_path / "bad_utf8_brand.json"
    bad_utf8.write_bytes(b"\xff\xfe\x00\x80not-utf8")
    with pytest.raises(bf.BrandFileError):
        bf.load_brand_file(bad_utf8)

    bad_json = tmp_path / "bad_json_brand.json"
    bad_json.write_text("{broken json", encoding="utf-8")
    with pytest.raises(bf.BrandFileError):
        bf.load_brand_file(bad_json)

    for stem, payload in (("arr_brand", "[1, 2, 3]"), ("null_brand", "null"), ("str_brand", '"hello"')):
        p = tmp_path / f"{stem}.json"
        p.write_text(payload, encoding="utf-8")
        with pytest.raises(bf.BrandFileError):
            bf.load_brand_file(p)


def test_rt001_load_brands_non_strict_skips_corrupt_keeps_healthy(tmp_path: Path, caplog) -> None:
    bf.clear_cache()
    healthy = _sample_doc(brand_id="healthy_brand", name="Healthy Brand")
    bf.save_brand_file(healthy, tmp_path)

    (tmp_path / "corrupt_utf8.json").write_bytes(b"\xff\xfe\x80\x81")
    (tmp_path / "corrupt_list.json").write_text('["not", "a", "dict"]', encoding="utf-8")
    (tmp_path / "corrupt_schema.json").write_text(json.dumps({"schema_version": 99}), encoding="utf-8")

    with caplog.at_level("WARNING"):
        loaded = bf.load_brands(tmp_path)

    assert set(loaded.keys()) == {"healthy_brand"}
    assert bf.find_brand("healthy_brand", brands_dir=tmp_path) is not None
    # Corrupt brands fail closed: never partially loaded.
    assert bf.find_brand("corrupt_utf8", brands_dir=tmp_path) is None
    assert bf.find_brand("corrupt_list", brands_dir=tmp_path) is None
    assert bf.find_brand("corrupt_schema", brands_dir=tmp_path) is None
    assert any("corrupt_utf8" in rec.message or "Skipping invalid brand file" in rec.message for rec in caplog.records)


def test_rt001_load_brands_strict_raises_even_after_non_strict_cache(tmp_path: Path) -> None:
    bf.clear_cache()
    bf.save_brand_file(_sample_doc(brand_id="good_brand", name="Good Brand"), tmp_path)
    (tmp_path / "broken_brand.json").write_bytes(b"\xff\xfeinvalid")

    loaded = bf.load_brands(tmp_path, strict=False)
    assert set(loaded.keys()) == {"good_brand"}

    with pytest.raises(bf.BrandFileError):
        bf.load_brands(tmp_path, strict=True)


def test_rt001_import_creators_survives_corrupt_brand_file_on_disk(tmp_path: Path) -> None:
    bf.save_brand_file(_sample_doc(brand_id="ok_import_brand", name="OK Import Brand"), tmp_path)
    (tmp_path / "poison_utf8.json").write_bytes(b"\xff\xfe\xfd")
    (tmp_path / "poison_arr.json").write_text("[]", encoding="utf-8")

    env = dict(os.environ)
    env["BRAND_FILES_DIR"] = str(tmp_path)
    env["PYTHONPATH"] = os.pathsep.join([str(REPO_ROOT), env.get("PYTHONPATH", "")]).strip(os.pathsep)
    code = (
        "from robotapp.warmup import creators, brand_files; "
        "assert 'ok_import_brand' in creators.BRANDS; "
        "assert 'poison_utf8' not in creators.BRANDS; "
        "assert brand_files.find_brand('poison_utf8') is None; "
        "print('IMPORT_OK')"
    )
    res = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, timeout=30)
    assert res.returncode == 0, f"stderr={res.stderr}\nstdout={res.stdout}"
    assert "IMPORT_OK" in res.stdout


# ---------------------------------------------------------------------------
# RT-003: Secret-rejection bypasses (keys + values)
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "secret_key",
    [
        "pwd",
        "my_pwd",
        "passwd",
        "pass-phrase",
        "passPhrase",
        "session_id",
        "SESSION-ID",
        "bearer_header",
        "oauth_client",
        "authorization",
        "credential",
        "api-key",
        "api\u200bkey",
        "private-key",
        "proxy_url",
        "proxy-url",
        "auth",
        "A\u200bU\u200bT\u200bH",
        "c\u200bookie",
        "to-ken",
        "sec_ret",
    ],
)
def test_rt003_secret_keys_normalized_variants_rejected(secret_key: str) -> None:
    doc = _sample_doc()
    doc[secret_key] = "harmless"
    with pytest.raises(bf.BrandFileError, match="secret"):
        bf.validate_brand_data(doc)


@pytest.mark.parametrize(
    "bad_url",
    [
        "http://alice:supersecret@1.2.3.4:8080",
        "https://user:p4ssw0rd@proxy.example.com:443/path",
        "socks5://pxuser:pxpass@10.0.0.5:1080",
    ],
)
def test_rt003_secret_value_proxy_url_with_credentials_rejected(bad_url: str) -> None:
    doc = _sample_doc()
    doc["notes"] = f"use {bad_url} for uploads"
    with pytest.raises(bf.BrandFileError, match="secret"):
        bf.validate_brand_data(doc)

    doc2 = _sample_doc()
    doc2["niche"]["keywords"].append(bad_url)
    with pytest.raises(bf.BrandFileError, match="secret"):
        bf.validate_brand_data(doc2)


@pytest.mark.parametrize(
    "bad_val",
    [
        "Bearer eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9",
        "sk-ant-api03-abcdefgh12345678",
        "ghp_1234567890abcdefghij",
        "AIzaSyD1234567890abcdef",
        "password=mysecretvalue",
        "passwd: mysecretvalue",
        "api_key=live_9999999",
        "api-key: live_9999999",
        "access_token=tok_abcdef",
        "access-token: tok_abcdef",
    ],
)
def test_rt003_secret_value_tokens_and_assignments_rejected(bad_val: str) -> None:
    doc = _sample_doc()
    doc["notes"] = bad_val
    with pytest.raises(bf.BrandFileError, match="secret"):
        bf.validate_brand_data(doc)

    doc2 = _sample_doc()
    doc2["niche"]["search_queries"].append(bad_val)
    with pytest.raises(bf.BrandFileError, match="secret"):
        bf.validate_brand_data(doc2)


def test_rt003_secret_value_with_zero_width_obfuscation_rejected() -> None:
    doc = _sample_doc()
    doc["notes"] = "sk-\u200bant-api03-abcdefgh123456"
    with pytest.raises(bf.BrandFileError, match="secret"):
        bf.validate_brand_data(doc)

    doc2 = _sample_doc()
    doc2["notes"] = "pass\u200bword=hunter2"
    with pytest.raises(bf.BrandFileError, match="secret"):
        bf.validate_brand_data(doc2)


def test_rt003_zero_false_positives_on_all_checked_in_brand_files() -> None:
    bf.clear_cache()
    loaded = bf.load_brands(BRANDS_DIR, strict=True)
    assert set(loaded.keys()) == {"f3a1aa5a", "a271b3cb", "42637bcb", "a3fbbea9"}


# ---------------------------------------------------------------------------
# RT-004: Same-process temp-file race & lockless write in save_brand_file()
# ---------------------------------------------------------------------------

def test_rt004_concurrent_same_process_saves_no_temp_race(tmp_path: Path) -> None:
    def _worker(idx: int) -> None:
        for step in range(8):
            doc = _sample_doc(
                brand_id="race_brand_one",
                name="Race Brand One",
                notes=f"worker={idx} step={step}",
            )
            bf.save_brand_file(doc, tmp_path)

    with ThreadPoolExecutor(max_workers=8) as pool:
        futs = [pool.submit(_worker, i) for i in range(8)]
        for f in futs:
            f.result()

    assert (tmp_path / ".brands.lock").exists()
    assert list(tmp_path.glob("*.tmp")) == []
    final_doc = bf.load_brand_file(tmp_path / "race_brand_one.json")
    assert final_doc["brand_id"] == "race_brand_one"


def test_rt004_temp_file_cleaned_up_on_replace_error(tmp_path: Path, monkeypatch) -> None:
    doc = _sample_doc(brand_id="cleanup_brand", name="Cleanup Brand")

    def _boom(_src, _dst):
        raise OSError("simulated replace failure")

    monkeypatch.setattr(os, "replace", _boom)
    with pytest.raises(OSError, match="simulated replace failure"):
        bf.save_brand_file(doc, tmp_path)

    assert list(tmp_path.glob("*.tmp")) == []
    assert not (tmp_path / "cleanup_brand.json").exists()


def test_rt004_save_rejects_brand_key_collision(tmp_path: Path) -> None:
    id1 = "deadbeef" + "1" * 24
    id2 = "deadbeef" + "2" * 24
    bf.save_brand_file(_sample_doc(brand_id=id1, name="Brand One"), tmp_path)
    with pytest.raises(bf.BrandFileError, match="brand_key"):
        bf.save_brand_file(_sample_doc(brand_id=id2, name="Brand Two"), tmp_path)
    assert (tmp_path / f"{id1}.json").is_file()
    assert not (tmp_path / f"{id2}.json").exists()


# ---------------------------------------------------------------------------
# RT-005: Uncapped test-brand bypass & missing brand_file fail-open
# ---------------------------------------------------------------------------

def test_rt005_uncapped_laptop_brand_with_null_phone_space_never_uncaps_phone(tmp_path: Path) -> None:
    bf.clear_cache()
    bf.clear_registered_brand_files()
    try:
        doc = _sample_doc(
            brand_id="b7777777777777777777777777777777",
            name="Laptop Test Brand",
            device_mode="laptop",
            phone_space_user=None,
            test_brand=True,
            uncapped=True,
        )
        bpath = bf.save_brand_file(doc, tmp_path)
        spec = WarmupSpec.from_json({
            "proto": 1,
            "job_id": "job-rt005-null-space",
            "brand": "Laptop Test Brand",
            "brand_id": doc["brand_id"],
            "brand_file": str(bpath),
            "user": 13,
            "profile_id": "prof-rt005",
            "platform": "instagram",
            "day_index": 3,
            "targets": {"watch_time_s": 300, "likes": 25},
        })
        drv = WarmupSessionDriver(spec, FakePhone(guard=fake_warmup_guard()), FakeWarmupScreen(spec), lambda _e: None)
        assert drv._is_uncapped_brand_session() is False
        drv.begin_item("niche", est_len_s=20.0, len_src="given")
        drv.watch_slice_loop(18.0)
        drv.writes = 15
        assert drv.can_write("like") is False
        assert drv.writes_refused.get("session_cap", 0) >= 1
    finally:
        bf.clear_registered_brand_files()
        bf.clear_cache()


def test_rt005_uncapped_brand_respects_zero_recovery_factor(tmp_path: Path, monkeypatch) -> None:
    bf.clear_cache()
    bf.clear_registered_brand_files()
    try:
        doc = _sample_doc(
            brand_id="b8888888888888888888888888888888",
            name="Phone Test Brand",
            device_mode="phone",
            phone_space_user=12,
            test_brand=True,
            uncapped=True,
        )
        bpath = bf.save_brand_file(doc, tmp_path)
        spec = WarmupSpec.from_json({
            "proto": 1,
            "job_id": "job-rt005-zero-factor",
            "brand": "Phone Test Brand",
            "brand_id": doc["brand_id"],
            "brand_file": str(bpath),
            "user": 12,
            "profile_id": "prof-rt005-zero",
            "platform": "instagram",
            "day_index": 3,
            "targets": {"watch_time_s": 300, "likes": 25, "comments": 3},
        })
        drv = WarmupSessionDriver(spec, FakePhone(guard=fake_warmup_guard()), FakeWarmupScreen(spec), lambda _e: None)
        assert drv._is_uncapped_brand_session() is True

        future = datetime.now(timezone.utc) + timedelta(hours=6)
        zero_flag = RecoveryFlag(reason="cooldown", cap_factor=0.0, cap_factor_until=future)
        monkeypatch.setattr(drv, "recovery_flag", lambda: zero_flag)
        drv.begin_item("niche", est_len_s=20.0, len_src="given")
        drv.watch_slice_loop(18.0)
        drv.writes = 0
        drv.comments = 0
        assert drv.can_write("like") is False
        assert drv.can_write("comment") is False
        assert drv.writes_refused.get("session_cap", 0) == 2
    finally:
        bf.clear_registered_brand_files()
        bf.clear_cache()


def test_rt005_warmup_spec_missing_brand_file_fails_closed(tmp_path: Path) -> None:
    missing = tmp_path / "does_not_exist.json"
    with pytest.raises(RobotError, match="brand_file"):
        WarmupSpec.from_json({
            "proto": 1,
            "job_id": "job-missing-bf",
            "brand": "Ghost Brand",
            "brand_id": "ghost_brand",
            "brand_file": str(missing),
            "user": 13,
            "profile_id": "prof-ghost",
            "platform": "instagram",
            "day_index": 1,
            "targets": {"watch_time_s": 120},
        })


def test_rt005_sitting_missing_brand_file_fails_closed(tmp_path: Path) -> None:
    missing = tmp_path / "missing_sitting_brand.json"
    with pytest.raises(RobotError, match="brand_file"):
        Sitting.from_json({
            "proto": 1,
            "job_id": "sit-missing-bf",
            "brand": "Ghost Brand",
            "brand_file": str(missing),
            "posts": [],
        })


# ---------------------------------------------------------------------------
# RT-006: GTA 6 off-limits & Samsung forbidden-device bypasses
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "ref",
    [
        GTA6_ID,
        "a71775cd",
        "a71775cde9e4",
        "a717-75cd-e9e4",
        "A71775CDE9E44208",
        "GTA 6",
        "gta6",
        "G\u200bT\u200bA 6",
        "\u202eGTA 6",
        "ＧＴＡ　６",
        "GTA VI",
        "gta_vi_clips",
        "G.T.A. VI",
        "Grand-Theft-Auto",
        "grand_theft_auto_vi",
    ],
)
def test_rt006_is_off_limits_ref_catches_obfuscation_and_prefixes(ref: str) -> None:
    assert bf.is_off_limits_ref(ref) is True


def test_rt006_validate_brand_data_blocks_off_limits_in_niche_fields() -> None:
    cases = [
        lambda d: d["niche"].__setitem__("topic", "GTA VI Gameplay"),
        lambda d: d["niche"]["main_creator"].__setitem__("name", "Grand Theft Auto Hub"),
        lambda d: d["niche"]["main_creator"].__setitem__("handle", "gtavi_daily"),
        lambda d: d["niche"]["keywords"].append("G\u200bTA 6 trailer"),
        lambda d: d["niche"]["search_queries"].append("a71775cde9e4 clips"),
    ]
    for mutate in cases:
        doc = _sample_doc()
        mutate(doc)
        with pytest.raises(bf.BrandFileError, match="off-limits"):
            bf.validate_brand_data(doc)


@pytest.mark.parametrize(
    "model",
    [
        "SM S936B",
        "S936B",
        "SM-S936B",
        "SM_S918B",
        "Galaxy S25+",
        "Galaxy",
        "Samsung",
        "Ｓａｍｓｕｎｇ",
        "SM\u200bS936B",
        "RRCY1032Y6F",
        "192.168.1.67",
    ],
)
def test_rt006_forbidden_samsung_phone_models_blocked(model: str) -> None:
    doc = _sample_doc(device_mode="phone", phone_space_user=12, phone_model="Infinix_X6815D")
    doc["device"]["phone_model"] = model
    with pytest.raises(bf.BrandFileError, match="forbidden device"):
        bf.validate_brand_data(doc)


def test_rt006_warmup_spec_blocks_off_limits_by_brand_name_or_prefix() -> None:
    for body_patch in (
        {"brand_id": "a71775cde9e4", "brand": "Normal Name"},
        {"brand_id": "clean_brand_id", "brand": "GTA VI Clips"},
        {"brand_id": "clean_brand_id", "brand": "G\u200bTA 6"},
    ):
        payload = {
            "proto": 1,
            "job_id": "job-gta-bypass",
            "user": 13,
            "profile_id": "prof-gta",
            "platform": "instagram",
            "day_index": 1,
            "targets": {"watch_time_s": 120},
            **body_patch,
        }
        with pytest.raises(RobotError, match="off-limits"):
            WarmupSpec.from_json(payload)


# ---------------------------------------------------------------------------
# RT-007: Windows reserved filenames & path traversal
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "reserved",
    ["con", "prn", "aux", "nul", "com1", "com9", "lpt1", "lpt9", "CON", "Nul"],
)
def test_rt007_windows_reserved_brand_ids_rejected_everywhere(reserved: str, tmp_path: Path) -> None:
    doc = _sample_doc()
    doc["brand_id"] = reserved.lower()
    doc["brand_key"] = reserved.lower()
    with pytest.raises(bf.BrandFileError):
        bf.validate_brand_data(doc)
    with pytest.raises(bf.BrandFileError):
        bf.save_brand_file(doc, tmp_path)
    with pytest.raises(bf.BrandFileError):
        bf.load_brand_file(tmp_path / f"{reserved}.json")
    assert bf.delete_brand_file(reserved, tmp_path) is False


@pytest.mark.parametrize("bad_id", ["../escape", "sub/dir", "sub\\dir", "schema", "a"])
def test_rt007_path_traversal_brand_ids_rejected(bad_id: str, tmp_path: Path) -> None:
    doc = _sample_doc()
    doc["brand_id"] = bad_id
    doc["brand_key"] = bad_id
    with pytest.raises(bf.BrandFileError):
        bf.validate_brand_data(doc)
    with pytest.raises(bf.BrandFileError):
        bf.save_brand_file(doc, tmp_path)
    assert bf.delete_brand_file(bad_id, tmp_path) is False

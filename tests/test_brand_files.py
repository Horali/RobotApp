"""Tests for schema-validated per-brand JSON files (Step 2: schema, loader, safety guards, 1:1 parity)."""

from __future__ import annotations

import ast
import hashlib
import json
from pathlib import Path

import pytest

from robotapp.warmup import brand_files as bf
from robotapp.warmup import creators, plan, seedbench

REPO_ROOT = Path(__file__).resolve().parents[1]
BRANDS_DIR = REPO_ROOT / "presets" / "brands"

G2G = "f3a1aa5ae667442fb1f2b799ccad30c7"
SPEED = "a271b3cbb90546c8af2c937323f58977"
TIMMY = "42637bcb169a49798e1507ef3815d5be"
VTUBERS = "a3fbbea9b9fb493bb1473577aa94ad95"
GTA6 = "a71775cde9e44208b00c71b2be00fdce"


def test_brand_files_module_is_standalone_stdlib_only() -> None:
    """brand_files.py must have zero repo imports so RobotApp and ClipMaker share the exact same file."""
    tree = ast.parse(Path(bf.__file__).read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            assert node.level == 0 and not (node.module or "").startswith("robotapp")
        if isinstance(node, ast.Import):
            assert all(not a.name.startswith("robotapp") for a in node.names)


def test_all_four_checked_in_brand_files_load_and_validate() -> None:
    bf.clear_cache()
    loaded = bf.load_brands(BRANDS_DIR)
    assert set(loaded.keys()) == {"f3a1aa5a", "a271b3cb", "42637bcb", "a3fbbea9"}
    assert (BRANDS_DIR / "schema.json").is_file()
    schema = json.loads((BRANDS_DIR / "schema.json").read_text(encoding="utf-8"))
    assert schema["properties"]["schema_version"]["const"] == bf.SCHEMA_VERSION

    # Check exact metadata & safety boundaries on all 4 brands.
    g2g = bf.find_brand(G2G, brands_dir=BRANDS_DIR)
    assert g2g is not None
    assert g2g["device"]["mode"] == "phone"
    assert g2g["device"]["phone_space_user"] == 0
    assert g2g["proxy_id"] == ""
    assert g2g["platforms"]["tiktok"]["package"] == "com.ss.android.ugc.trill"
    assert g2g["caps"]["test_brand"] is False and g2g["caps"]["uncapped"] is False

    vt = bf.find_brand("vtubers", brands_dir=BRANDS_DIR)
    assert vt is not None
    assert vt["brand_id"] == VTUBERS
    assert vt["device"]["phone_space_user"] == 11
    assert vt["caps"]["test_brand"] is True and vt["caps"]["uncapped"] is True
    assert vt["niche"]["image_check_enabled"] is True
    assert bf.is_uncapped_test_brand(VTUBERS, brands_dir=BRANDS_DIR) is True
    assert bf.is_uncapped_test_brand(SPEED, brands_dir=BRANDS_DIR) is False
    assert bf.is_uncapped_test_brand(TIMMY, brands_dir=BRANDS_DIR) is False
    assert bf.is_uncapped_test_brand(G2G, brands_dir=BRANDS_DIR) is False


def test_four_brands_convert_1_to_1_with_creators_module() -> None:
    """Brand files must produce exact 1:1 creator entries and frozen vtubers checksum."""
    entries = bf.load_creator_entries(BRANDS_DIR)
    for key in ("f3a1aa5a", "a271b3cb", "42637bcb", "a3fbbea9"):
        file_entry = {
            k: v for k, v in entries[key].items()
            if k not in ("ocr_confusable_roots", "camel_split_allowed_short")
        }
        legacy_entry = {
            k: v for k, v in creators.BRANDS[key].items()
            if k not in ("ocr_confusable_roots", "camel_split_allowed_short")
        }
        assert file_entry == legacy_entry, f"Creator entry drift for {key}"

    # Verify frozen vtubers checksum explicitly.
    vt_terms = tuple(sorted(creators.niche_terms("vtubers")))
    assert vt_terms == seedbench.FROZEN_VTUBERS_TERMS
    sha = hashlib.sha256("\n".join(vt_terms).encode("utf-8")).hexdigest()
    assert sha == seedbench.FROZEN_VTUBERS_SHA256


@pytest.mark.parametrize(
    "bad_patch,err_match",
    [
        ({"brand_id": GTA6, "brand_key": "a71775cd"}, "off-limits"),
        ({"name": "GTA 6 Clips"}, "off-limits"),
        ({"aliases": ["my brand", "gta6 clips"]}, "off-limits"),
        ({"device": {"mode": "phone", "phone_space_user": 0, "phone_model": "Infinix_X6815D", "chameleon_folder_id": "", "chameleon_profile_ids": {}}}, "User 0"),
        ({"device": {"mode": "laptop", "phone_space_user": 10, "phone_model": "", "chameleon_folder_id": "", "chameleon_profile_ids": {}}}, "must be null"),
        ({"device": {"mode": "phone", "phone_space_user": 13, "phone_model": "SM_S936B", "chameleon_folder_id": "", "chameleon_profile_ids": {}}}, "forbidden device"),
        ({"caps": {"test_brand": False, "uncapped": True, "warmup_speed": "fast", "max_writes_per_session": None, "max_comments_per_session": None, "max_searches_per_day": None, "posting_per_day": None}}, "test_brand=true"),
        ({"proxy_password": "nope"}, "forbidden secret-like key"),
        ({"extra_unknown_field": 123}, "unexpected keys"),
        ({"schema_version": 2}, "schema_version"),
    ],
)
def test_schema_validator_rejects_unsafe_and_invalid_brand_files(bad_patch: dict, err_match: str) -> None:
    base = bf.build_brand_data(
        brand_id="test_cooking_brand",
        name="Chef Clips",
        topic="cooking",
        keywords=["cooking", "pasta"],
        search_queries=["easy pasta recipe"],
        platforms=["tiktok", "instagram", "youtube"],
        device_mode="laptop",
    )
    base.update(bad_patch)
    with pytest.raises(bf.BrandFileError, match=err_match):
        bf.validate_brand_data(base)


def test_validator_rejects_bad_regex_and_bad_email_type() -> None:
    base = bf.build_brand_data(brand_id="regex_test", name="Regex Test", device_mode="laptop")
    base["niche"]["fan_handle_patterns"] = ["[unclosed"]
    with pytest.raises(bf.BrandFileError, match="invalid regex"):
        bf.validate_brand_data(base)

    base2 = bf.build_brand_data(brand_id="email_test", name="Email Test", device_mode="laptop")
    base2["platforms"]["tiktok"]["email_type"] = "yahoo"
    with pytest.raises(bf.BrandFileError, match="email_type"):
        bf.validate_brand_data(base2)


def test_save_load_delete_and_mtime_reload_for_new_brand(tmp_path: Path) -> None:
    doc = bf.build_brand_data(
        brand_id="une_anime_clips",
        name="Une Anime Clips",
        topic="anime",
        owner="une",
        gaming=False,
        keywords=["anime", "shonen", "jujutsu kaisen"],
        search_queries=["anime fight scenes", "jujutsu kaisen clips"],
        main_creator={"name": "Anime Hub", "handle": "animehub"},
        fan_pages=[{"name": "JJK Edits", "handle": "jjkedits"}],
        related_creators=[{"name": "Crunchyroll", "handle": "crunchyroll"}],
        platforms=["tiktok", "instagram", "youtube"],
        email_types={"tiktok": "google-signin", "instagram": "devloop alias", "youtube": "gmail"},
        device_mode="phone",
        phone_space_user=14,
        phone_model="Infinix_X6815D",
        proxy_id="proxy-une-1",
        language="Indonesian",
        region="ID",
        target_locale="id-ID",
        timezone="Asia/Jakarta",
    )
    assert bf.load_brands(tmp_path) == {}
    saved = bf.save_brand_file(doc, tmp_path)
    assert saved.name == "une_anime_clips.json"

    # Mtime cache detects new file without restart.
    found = bf.find_brand("Une Anime Clips", brands_dir=tmp_path)
    assert found is not None
    assert found["brand_id"] == "une_anime_clips"
    assert found["platforms"]["tiktok"]["email_type"] == "google_signin"
    assert found["platforms"]["instagram"]["email_type"] == "devloop_alias"
    assert found["platforms"]["youtube"]["email_type"] == "gmail"
    assert found["locale"]["region"] == "ID"
    assert found["device"]["phone_space_user"] == 14

    # Niche matching math on the brand file's keywords/queries.
    kw = plan.niche_keywords(found["niche"]["search_queries"], found["niche"]["keywords"])
    assert plan.niche_match("best jujutsu kaisen fight", kw) == "jujutsu kaisen"

    assert bf.delete_brand_file("une_anime_clips", tmp_path) is True
    assert bf.find_brand("une_anime_clips", brands_dir=tmp_path) is None

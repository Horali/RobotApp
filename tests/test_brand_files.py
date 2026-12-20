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
        ({"device": {"mode": "phone", "phone_space_user": 0, "phone_model": "Infinix_X6815D", "chameleon_folder_id": "", "chameleon_profile_ids": {}}, "proxy_id": "proxy-ny-1"}, "User 0"),
        ({"device": {"mode": "phone", "phone_space_user": 13, "phone_model": "Infinix_X6815D", "chameleon_folder_id": "", "chameleon_profile_ids": {}}}, "expected one of"),
        ({"device": {"mode": "laptop", "phone_space_user": 10, "phone_model": "", "chameleon_folder_id": "", "chameleon_profile_ids": {}}}, "must be null"),
        ({"device": {"mode": "phone", "phone_space_user": 10, "phone_model": "SM_S936B", "chameleon_folder_id": "", "chameleon_profile_ids": {}}}, "forbidden device"),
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
        phone_space_user=12,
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
    assert found["device"]["phone_space_user"] == 12
    assert bf.find_brand_by_space(12, brands_dir=tmp_path)["brand_id"] == "une_anime_clips"

    # Niche matching math on the brand file's keywords/queries.
    kw = plan.niche_keywords(found["niche"]["search_queries"], found["niche"]["keywords"])
    assert plan.niche_match("best jujutsu kaisen fight", kw) == "jujutsu kaisen"

    assert bf.delete_brand_file("une_anime_clips", tmp_path) is True
    assert bf.find_brand("une_anime_clips", brands_dir=tmp_path) is None


_PARITY_TEXTS = [
    "@ishowspeed wild stream moment",
    "ishowspeedclips speed goes crazy",
    "@kaicenat and adinross stream",
    "skiimasktimmy extraction shooter pistol only",
    "@jynxzi clutch highlight",
    "@theg2gchannel nba hot takes tonight",
    "grind to glory boxing sports debate",
    "fortnite ranked victory royale",
    "hololive english mori calliope debut",
    "KosekiBijou biboo funny clip",
    "momenzuvt hololive clip",
    "pekora and miko collab stream",
    "random pasta cooking vlog",
    "",
]


def test_step3_file_vs_legacy_parity_for_all_four_brands(monkeypatch, tmp_path: Path) -> None:
    """File-driven creators and legacy-fallback creators give 100% identical niche/seed outputs."""
    brands = [G2G, SPEED, TIMMY, VTUBERS, "f3a1aa5a", "a271b3cb", "42637bcb", "a3fbbea9",
              "G2GChannel Clips", "Speed Expedia Clips", "Timmy Clips", "vtubers Clips", GTA6, "unknown_brand"]

    # 1. Capture outputs served from presets/brands/*.json.
    bf.clear_cache()
    bf.clear_registered_brand_files()
    for b in (G2G, SPEED, TIMMY, VTUBERS):
        assert creators.brand_source(b) == "file", f"{b} must load from presets/brands/"

    from_files: dict[str, dict] = {}
    for b in brands:
        from_files[b] = {
            "known": creators.known_brand(b),
            "terms": creators.niche_terms(b, ["fortnite", "custom_kw"]),
            "seeds": creators.seed_creators(b),
            "seeds_ig": creators.seed_creators(b, platform="instagram"),
            "seeds_tt": creators.seed_creators(b, platform="tiktok"),
            "seeds_yt": creators.seed_creators(b, platform="youtube"),
            "allow_ig": creators.platform_seed_allowlist(b, "instagram"),
            "allow_tt": creators.platform_seed_allowlist(b, "tiktok"),
            "allow_yt": creators.platform_seed_allowlist(b, "youtube"),
            "reasons": [creators.niche_reason(t, b, ["fortnite"]) for t in _PARITY_TEXTS],
            "is_niche": [creators.is_niche(t, b, ["fortnite"]) for t in _PARITY_TEXTS],
            "ocr": [creators.niche_reason("", b, ocr_text=t) for t in ("#holoive", "@lsakiRiona", "ishowspeed")],
        }

    # 2. Switch BRAND_FILES_DIR to an empty dir so legacy fallback handles every brand.
    empty_dir = tmp_path / "empty_brands"
    empty_dir.mkdir()
    monkeypatch.setenv("BRAND_FILES_DIR", str(empty_dir))
    bf.clear_cache()
    for b in (G2G, SPEED, TIMMY, VTUBERS):
        assert creators.brand_source(b) == "legacy", f"{b} should fall back to _LEGACY_BRANDS"

    for b in brands:
        assert creators.known_brand(b) == from_files[b]["known"], b
        assert creators.niche_terms(b, ["fortnite", "custom_kw"]) == from_files[b]["terms"], b
        assert creators.seed_creators(b) == from_files[b]["seeds"], b
        assert creators.seed_creators(b, platform="instagram") == from_files[b]["seeds_ig"], b
        assert creators.seed_creators(b, platform="tiktok") == from_files[b]["seeds_tt"], b
        assert creators.seed_creators(b, platform="youtube") == from_files[b]["seeds_yt"], b
        assert creators.platform_seed_allowlist(b, "instagram") == from_files[b]["allow_ig"], b
        assert creators.platform_seed_allowlist(b, "tiktok") == from_files[b]["allow_tt"], b
        assert creators.platform_seed_allowlist(b, "youtube") == from_files[b]["allow_yt"], b
        assert [creators.niche_reason(t, b, ["fortnite"]) for t in _PARITY_TEXTS] == from_files[b]["reasons"], b
        assert [creators.is_niche(t, b, ["fortnite"]) for t in _PARITY_TEXTS] == from_files[b]["is_niche"], b
        assert [creators.niche_reason("", b, ocr_text=t) for t in ("#holoive", "@lsakiRiona", "ishowspeed")] == from_files[b]["ocr"], b


def test_step3_fifth_brand_runs_end_to_end_via_brand_file_without_code_edit(tmp_path: Path) -> None:
    """A 5th brand file registered via WarmupSpec.brand_file drives niche, seeds, timezone, and caps."""
    from robotapp.fake import FakePhone, fake_warmup_guard
    from robotapp.sitting import Sitting
    from robotapp.warmup.base import WarmupSessionDriver, WarmupSpec
    from robotapp.warmup.fake_screen import FakeWarmupScreen

    bf.clear_cache()
    bf.clear_registered_brand_files()
    try:
        doc = bf.build_brand_data(
            brand_id="b5555555555555555555555555555555",
            name="Chef Pasta Clips",
            topic="Italian Cooking",
            kind="niche",
            owner="une",
            gaming=False,
            keywords=["pasta", "carbonara", "trattoria"],
            search_queries=["homemade carbonara", "italian street food"],
            main_creator={"name": "Chef Marco", "handle": "chefmarco"},
            fan_pages=[{"name": "Pasta Daily", "handle": "pastadaily"}],
            related_creators=[{"name": "Nonna Cooks", "handle": "nonnacooks"}],
            platforms=["tiktok", "instagram", "youtube"],
            email_types={"tiktok": "google_signin", "instagram": "devloop_alias", "youtube": "gmail"},
            device_mode="phone",
            phone_space_user=12,
            phone_model="Infinix_X6815D",
            proxy_id="proxy-test-5",
            language="English",
            region="US",
            target_locale="en-US",
            timezone="America/Chicago",
            test_brand=True,
            uncapped=True,
        )
        bpath = bf.save_brand_file(doc, tmp_path)

        spec = WarmupSpec.from_json({
            "proto": 1,
            "job_id": "job-brand5",
            "brand": "Chef Pasta Clips",
            "brand_id": doc["brand_id"],
            "brand_file": str(bpath),
            "user": 12,
            "profile_id": "prof-brand5",
            "platform": "instagram",
            "day_index": 3,
            "targets": {"watch_time_s": 300, "likes": 25},
        })
        assert spec.time_zone == "America/Chicago"
        assert spec.search_queries == ["homemade carbonara", "italian street food"]
        assert "carbonara" in spec.niche_keywords
        assert "chefmarco" in spec.niche_keywords
        assert "fortnite" not in spec.niche_keywords  # gaming=False strips generic gaming words
        assert creators.is_niche("@chefmarco making fresh carbonara", doc["brand_id"]) is True
        assert creators.is_niche("fortnite solo clutch", doc["brand_id"], ["fortnite"]) is False
        assert creators.seed_creators(doc["brand_id"])[0] == {"name": "Chef Marco", "handle": "chefmarco", "role": "main"}

        # Uncapped test_brand file lifts session write cap on its configured space (12), not on another space (10).
        drv = WarmupSessionDriver(spec, FakePhone(guard=fake_warmup_guard()), FakeWarmupScreen(spec), lambda _e: None)
        drv.begin_item("niche", est_len_s=20.0, len_src="given")
        drv.watch_slice_loop(18.0)
        drv.writes = 20
        assert drv.can_write("like") is True

        # Sitting.from_json also accepts and registers brand_file cleanly.
        sitting = Sitting.from_json({
            "proto": 1,
            "job_id": "sit-brand5",
            "brand": "Chef Pasta Clips",
            "brand_file": str(bpath),
            "posts": [],
        })
        assert sitting.brand_file == str(bpath)
    finally:
        bf.clear_registered_brand_files()
        bf.clear_cache()
        creators._refresh_brands()


def test_signin_routes_and_user0_no_proxy_rule(tmp_path: Path) -> None:
    indo = bf.build_brand_data(
        brand_id="indo_home_clips",
        name="Indo Home Clips",
        platforms=["tiktok", "instagram", "youtube"],
        handles={"tiktok": "@indott", "instagram": "indoig", "youtube": "indoyt"},
        signin={"route": "gmail", "gmail": "indo.brand@gmail.com"},
        device_mode="phone",
        phone_space_user=0,
        proxy_id="",
        language="Indonesian",
        region="ID",
        target_locale="id-ID",
        timezone="Asia/Jakarta",
    )
    assert indo["device"]["phone_space_user"] == 0
    assert indo["platforms"]["tiktok"]["email_type"] == "google_signin"
    assert indo["platforms"]["instagram"]["email_type"] == "gmail"
    assert indo["platforms"]["youtube"]["email_type"] == "gmail"
    assert bf.signin_email_for(indo, "tiktok") == "indo.brand@gmail.com"
    assert bf.signin_email_for(indo, "instagram") == "indo.brand@gmail.com"
    assert bf.signin_email_for(indo, "youtube") == "indo.brand@gmail.com"

    bf.save_brand_file(indo, tmp_path)
    assert bf.brand_expected_handle("indo_home_clips", "tiktok", brands_dir=tmp_path) == "indott"
    assert bf.brand_signin_email("indo_home_clips", "youtube", brands_dir=tmp_path) == "indo.brand@gmail.com"

    dev = bf.build_brand_data(
        brand_id="us_devloop_clips",
        name="US Devloop Clips",
        platforms=["tiktok", "instagram", "youtube"],
        signin={
            "route": "devloop",
            "gmail": "us.yt@gmail.com",
            "tiktok_email": "tt123@devloop.store",
            "instagram_email": "ig456@devloop.store",
        },
        device_mode="phone",
        phone_space_user=10,
        proxy_id="dbe4201d-8721-48e2-8488-e1c09ab59f3a",
    )
    assert dev["platforms"]["tiktok"]["email_type"] == "devloop_alias"
    assert dev["platforms"]["instagram"]["email_type"] == "devloop_alias"
    assert dev["platforms"]["youtube"]["email_type"] == "gmail"
    assert bf.signin_email_for(dev, "tiktok") == "tt123@devloop.store"
    assert bf.signin_email_for(dev, "instagram") == "ig456@devloop.store"
    assert bf.signin_email_for(dev, "youtube") == "us.yt@gmail.com"


def test_per_device_chameleon_handles_preserve_phone_handle_and_override_laptop(tmp_path: Path) -> None:
    bf.clear_cache()
    # Phone always uses platforms.<app>.handle; laptop uses device.chameleon_handles.<app> when set.
    assert bf.brand_expected_handle(VTUBERS, "instagram", brands_dir=BRANDS_DIR) == "horalixscripts8"
    assert bf.brand_expected_handle(VTUBERS, "instagram", device="phone", brands_dir=BRANDS_DIR) == "horalixscripts8"
    assert bf.brand_expected_handle(VTUBERS, "instagram", device="laptop", brands_dir=BRANDS_DIR) == "vtubersclips90"
    assert bf.brand_expected_handle(VTUBERS, "tiktok", device="laptop", brands_dir=BRANDS_DIR) == "vtubersclips70"
    assert bf.brand_expected_handle(VTUBERS, "youtube", device="laptop", brands_dir=BRANDS_DIR) == "vtubersclips90"
    assert {"horalixscripts8", "vtubersclips90", "vtubersclips70"}.issubset(
        bf.brand_own_handles(VTUBERS, brands_dir=BRANDS_DIR)
    )

    doc = bf.build_brand_data(
        brand_id="dual_handle_brand",
        name="Dual Handle Brand",
        platforms=["tiktok", "instagram", "youtube"],
        handles={"tiktok": "tt_same", "instagram": "ig_phone", "youtube": "yt_same"},
        device_mode="both",
        phone_space_user=10,
        chameleon_handles={"instagram": "@ig_laptop"},
        proxy_id="px-1",
    )
    bf.save_brand_file(doc, tmp_path)
    assert bf.brand_expected_handle("dual_handle_brand", "instagram", device="phone", brands_dir=tmp_path) == "ig_phone"
    assert bf.brand_expected_handle("dual_handle_brand", "instagram", device="laptop", brands_dir=tmp_path) == "ig_laptop"
    assert bf.brand_expected_handle("dual_handle_brand", "tiktok", device="laptop", brands_dir=tmp_path) == "tt_same"

    with pytest.raises(bf.BrandFileError, match="unknown platform"):
        bf.build_brand_data(brand_id="bad_ch_p", name="Bad CH P", chameleon_handles={"snap": "x"})
    with pytest.raises(bf.BrandFileError, match="secret"):
        bf.build_brand_data(brand_id="bad_ch_s", name="Bad CH S", chameleon_handles={"instagram": "password=abc"})

"""Real-data harvester for Specialist M1 (Text M1a + Fast Visual M1b).

Sources (strictly read-only local files + free public no-login APIs; ZERO ADB calls):
1. Local RobotApp files:
   - ``presets/brands/*.json``
   - ``data/nichebench/`` (UI dumps, events, reports)
   - ``data/s11-2026-12-14/`` (UI dumps, probe metadata)
   - ``data/sst-tmp/`` & ``data/s3b-bench/`` (seedbench captioned JSONLs)
   - ``data/shots/`` (offline visual eval references; never bundled into Colab zip)
2. Local ClipMaker files (read-only sqlite URI ``?mode=ro``):
   - ``ClipMaker/data/warmup.db`` (``content_targets``, ``search_entries``, ``uploads``, ``personas``)
   - ``ClipMaker/data/*/twitch_clips.json`` & VOD ``look/`` / ``frames/`` images
3. Free public sources (disabled via ``--offline``):
   - Twitch public GraphQL API (clips + live streams + thumbnail URLs across 30+ niche & off-niche categories)
   - YouTube public Atom RSS feeds (VTubers, gaming/FPS, sports debate, MCOC, Indonesian gaming, off-niche)
   - HuggingFace Datasets Server public rows (off-niche news/lifestyle + spam/ad text negatives)

Strict zero-leakage splitting:
- Groups by canonical creator handle / clip ID / content hash so NO creator, clip, or caption crosses splits.
- Dedicated unseen-brand holdout profiles (``unseen_mcoc_fighting``, ``unseen_id_gaming``, ``unseen_indie_vtuber_en``)
  go 100% into ``frozen_test/`` (ZERO rows in train or val).
- Frozen holdout lives under ``data/ml/niche_specialist/frozen_test/`` and is strictly excluded by ``package_bundle.py``.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import hashlib
import json
import random
import re
import sqlite3
import sys
import time
import xml.etree.ElementTree as ET
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Sequence

import requests

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from ml.niche_specialist import FROZEN_TEST_SUBDIR, VISUAL_CLASS_TO_ID, VISUAL_CLASSES
from ml.niche_specialist.schema import (
    BrandProfile,
    TextSample,
    VisionSample,
    assign_group_split,
    audit_zero_leakage,
    clean_text,
    extract_hashtags,
    format_feed_item_text,
    infer_visual_classes_for_brand,
    is_off_limits_brand_ref,
    make_group_id,
    norm_handle,
    read_jsonl,
    stable_hash_id,
    validate_visual_class,
    write_jsonl,
)

DEFAULT_ROBOTAPP_DATA_DIR = Path(r"C:\Users\child\PROJECTS\RobotApp\data")
DEFAULT_CLIPMAKER_DATA_DIR = Path(r"C:\Users\child\PROJECTS\ClipMaker\data")
DEFAULT_OUTPUT_DIR = REPO_ROOT / "data" / "ml" / "niche_specialist"

TWITCH_GQL_URL = "https://gql.twitch.tv/gql"
TWITCH_PUBLIC_CLIENT_ID = "kimne78kx3ncx6brgo4mv6wki5h1ko"
USER_AGENT = "RobotApp-M1-ResearchHarvester/1.0 (+local-cpu-eval)"

# ---------------------------------------------------------------------------
# Brand catalog (presets/brands/*.json + broader multi-niche + unseen holdout)
# ---------------------------------------------------------------------------

EXTRA_MULTI_NICHE_BRANDS: tuple[BrandProfile, ...] = (
    BrandProfile(
        brand_key="fps_esports",
        brand_id="fps_esports_clips",
        name="FPS Esports Clips",
        topic="Competitive FPS & Extraction Shooters",
        gaming=True,
        keywords=(
            "valorant", "rainbow six", "r6 siege", "escape from tarkov", "tarkov",
            "apex legends", "cs2", "csgo", "warzone", "fortnite", "arc raiders",
            "clutch", "ace", "1v4", "1v5", "headshot", "ranked", "extraction",
        ),
        creators=("Jynxzi", "TenZ", "Shroud", "LVNDMARK", "ImperialHal"),
        search_queries=("valorant clutch clips", "r6 siege funny moments", "tarkov raid highlights"),
        visual_positive_classes=("fps_shooter_gameplay", "streamer_facecam_gaming"),
    ),
    BrandProfile(
        brand_key="open_world_sandbox",
        brand_id="open_world_sandbox_clips",
        name="Open World Sandbox Gaming",
        topic="Open World & Sandbox Gaming Clips",
        gaming=True,
        keywords=(
            "minecraft", "roblox", "gta rp", "gta v", "nopixel", "elden ring",
            "red dead", "speedrun", "hardcore", "modded", "sandbox", "roleplay",
            "open world", "survival", "boss fight",
        ),
        creators=("Dream", "CaseOh", "xQc", "Kai Cenat"),
        search_queries=("minecraft hardcore fail", "gta rp funny moments", "elden ring boss reaction"),
        visual_positive_classes=("open_world_sandbox_gaming", "streamer_facecam_gaming"),
    ),
    BrandProfile(
        brand_key="mobile_moba",
        brand_id="mobile_moba_clips",
        name="Mobile MOBA & Battle Royale",
        topic="Mobile MOBA & Battle Royale Gaming",
        gaming=True,
        keywords=(
            "mobile legends", "mlbb", "pubg mobile", "free fire", "brawl stars",
            "savage", "maniac", "mythic", "ranked", "chicken dinner", "squad wipe",
            "esports mobile", "mpl", "booyah",
        ),
        creators=("MPL", "PUBG Mobile Esports", "Brawl Stars"),
        search_queries=("mobile legends savage clips", "pubg mobile clutch", "free fire highlights"),
        visual_positive_classes=("mobile_fighting_moba_gaming", "streamer_facecam_gaming"),
    ),
    # --- STRICT UNSEEN HOLDOUT BRANDS (100% frozen_test ONLY, ZERO rows in train/val) ---
    BrandProfile(
        brand_key="unseen_mcoc_fighting",
        brand_id="unseen_mcoc_fighting",
        name="MCOC Mobile Fighting Clips",
        topic="Marvel Contest of Champions & Mobile Fighting Games",
        gaming=True,
        keywords=(
            "mcoc", "marvel contest of champions", "battlegrounds", "abyss of legends",
            "necropolis", "alliance war", "crystal opening", "6 star", "7 star",
            "tekken 8", "street fighter 6", "combo", "parry", "dex", "kabam",
        ),
        creators=("Seatin", "Lagacy", "Vega MCOC", "Brian Grant"),
        search_queries=("mcoc crystal opening", "marvel contest of champions battlegrounds", "tekken 8 comeback"),
        visual_positive_classes=("mobile_fighting_moba_gaming", "streamer_facecam_gaming"),
        unseen_holdout_brand=True,
    ),
    BrandProfile(
        brand_key="unseen_id_gaming",
        brand_id="unseen_id_gaming",
        name="Indonesian Gaming Clips",
        topic="Indonesian Gaming Streamers & Clips",
        gaming=True,
        keywords=(
            "windah basudara", "miawaug", "jess no limit", "brandonkent", "bocil kematian",
            "tamat", "mabar", "mlbb indo", "gta rp indo", "indopride", "free fire indo",
            "roblox indo", "valorant indo", "horor indo", "ngakak gaming",
        ),
        creators=("Windah Basudara", "MiawAug", "Jess No Limit", "BrandonKent"),
        search_queries=("windah basudara lucu", "miawaug game horor", "mlbb indonesia montage"),
        visual_positive_classes=("mobile_fighting_moba_gaming", "open_world_sandbox_gaming", "streamer_facecam_gaming"),
        unseen_holdout_brand=True,
    ),
    BrandProfile(
        brand_key="unseen_indie_vtuber_en",
        brand_id="unseen_indie_vtuber_en",
        name="Indie EN VTuber Clips",
        topic="Independent English VTubers & Live2D Streamers",
        gaming=False,
        keywords=(
            "indie vtuber", "envtuber", "live2d", "vtuber model", "debut stream",
            "neuro sama", "vedal", "filian", "shylily", "ironmouse", "dokibird",
            "chibidoki", "zentreya", "camila", "bao the whale", "numi", "cottontailva",
        ),
        creators=("Ironmouse", "Shylily", "Filian", "Vedal987", "Dokibird", "Chibidoki"),
        search_queries=("indie vtuber funny clips", "vedal neuro sama clips", "shylily stream highlights"),
        visual_positive_classes=("vtuber_avatar",),
        visual_veto_classes=(
            "non_vtuber_anime_art",
            "cosplay_live_action",
            "tiktok_shop_product_ad",
            "off_niche_lifestyle_pets_food",
            "blank_text_screen_or_ui",
        ),
        unseen_holdout_brand=True,
    ),
)


def load_brand_profiles(presets_dir: Path | None = None) -> dict[str, BrandProfile]:
    """Load all valid non-off-limits preset brands plus multi-niche & unseen holdout profiles."""
    bdir = presets_dir or (REPO_ROOT / "presets" / "brands")
    profiles: dict[str, BrandProfile] = {}

    if bdir.is_dir():
        for fpath in sorted(bdir.glob("*.json")):
            if fpath.stem.lower() == "schema":
                continue
            try:
                doc = json.loads(fpath.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            brand_id = str(doc.get("brand_id") or fpath.stem).strip().lower()
            brand_key = str(doc.get("brand_key") or brand_id[:8]).strip().lower()
            name = str(doc.get("name") or brand_key)
            if is_off_limits_brand_ref(brand_id) or is_off_limits_brand_ref(name):
                continue
            niche = doc.get("niche") or {}
            kws = tuple(str(k).strip() for k in (niche.get("keywords") or []) if str(k).strip())
            queries = tuple(str(q).strip() for q in (niche.get("search_queries") or []) if str(q).strip())
            creator_names: list[str] = []
            mc = niche.get("main_creator") or {}
            if mc.get("name"):
                creator_names.append(str(mc["name"]))
            for c in (*(niche.get("fan_pages") or []), *(niche.get("related_creators") or [])):
                if isinstance(c, dict) and c.get("name"):
                    creator_names.append(str(c["name"]))
            pos_vis, veto_vis = infer_visual_classes_for_brand(brand_key, gaming=bool(niche.get("gaming")), keywords=kws)
            profiles[brand_key] = BrandProfile(
                brand_key=brand_key,
                brand_id=brand_id,
                name=name,
                topic=str(niche.get("topic") or name),
                gaming=bool(niche.get("gaming")),
                keywords=kws,
                creators=tuple(dict.fromkeys(creator_names)),
                search_queries=queries,
                visual_positive_classes=pos_vis,
                visual_veto_classes=veto_vis,
                unseen_holdout_brand=False,
            )

    # Fallback to robotapp.warmup.creators.BRANDS when presets/brands/*.json are absent (e.g. on main)
    try:
        from robotapp.warmup import creators as _creators

        for bkey, entry in _creators.BRANDS.items():
            key_low = str(bkey).strip().lower()
            if key_low in profiles or is_off_limits_brand_ref(key_low):
                continue
            names = tuple(entry.get("names") or ())
            display = str(names[0]) if names else key_low
            if is_off_limits_brand_ref(display):
                continue
            kws = tuple(str(k).strip() for k in (entry.get("keywords") or ()) if str(k).strip())
            c_names: list[str] = []
            for c in (entry.get("main"), *(entry.get("fan_pages") or ()), *(entry.get("related") or ())):
                if isinstance(c, dict) and c.get("name"):
                    c_names.append(str(c["name"]))
            pos_vis, veto_vis = infer_visual_classes_for_brand(key_low, gaming=bool(entry.get("gaming")), keywords=kws)
            profiles[key_low] = BrandProfile(
                brand_key=key_low,
                brand_id=key_low,
                name=display,
                topic=display,
                gaming=bool(entry.get("gaming")),
                keywords=kws,
                creators=tuple(dict.fromkeys(c_names)),
                search_queries=(),
                visual_positive_classes=pos_vis,
                visual_veto_classes=veto_vis,
                unseen_holdout_brand=False,
            )
    except Exception:  # noqa: BLE001 - optional fallback only
        pass

    for extra in EXTRA_MULTI_NICHE_BRANDS:
        profiles.setdefault(extra.brand_key, extra)
    return profiles


# ---------------------------------------------------------------------------
# Twitch GQL public catalog (category -> target brand_keys, visual_class, role)
# ---------------------------------------------------------------------------

TWITCH_CATEGORY_SPECS: tuple[dict[str, Any], ...] = (
    # VTubers (positive for a3fbbea9)
    {"game": "VRChat", "brand_keys": ("a3fbbea9",), "visual_class": "vtuber_avatar", "role": "niche", "periods": ("ALL_TIME", "LAST_MONTH")},
    {"game": "VTubers", "brand_keys": ("a3fbbea9",), "visual_class": "vtuber_avatar", "role": "niche", "periods": ("ALL_TIME", "LAST_MONTH")},
    # FPS / Extraction Shooters (positive for 42637bcb Timmy & fps_esports)
    {"game": "VALORANT", "brand_keys": ("42637bcb", "fps_esports"), "visual_class": "fps_shooter_gameplay", "role": "niche", "periods": ("ALL_TIME", "LAST_MONTH", "LAST_WEEK")},
    {"game": "Tom Clancy's Rainbow Six Siege", "brand_keys": ("42637bcb", "fps_esports"), "visual_class": "fps_shooter_gameplay", "role": "niche", "periods": ("ALL_TIME", "LAST_MONTH", "LAST_WEEK")},
    {"game": "Escape from Tarkov", "brand_keys": ("42637bcb", "fps_esports"), "visual_class": "fps_shooter_gameplay", "role": "niche", "periods": ("ALL_TIME", "LAST_MONTH")},
    {"game": "Counter-Strike", "brand_keys": ("42637bcb", "fps_esports"), "visual_class": "fps_shooter_gameplay", "role": "niche", "periods": ("ALL_TIME", "LAST_MONTH")},
    {"game": "Apex Legends", "brand_keys": ("42637bcb", "fps_esports"), "visual_class": "fps_shooter_gameplay", "role": "niche", "periods": ("ALL_TIME", "LAST_MONTH")},
    {"game": "Fortnite", "brand_keys": ("42637bcb", "fps_esports"), "visual_class": "fps_shooter_gameplay", "role": "niche", "periods": ("ALL_TIME", "LAST_MONTH")},
    {"game": "Call of Duty: Warzone", "brand_keys": ("42637bcb", "fps_esports"), "visual_class": "fps_shooter_gameplay", "role": "niche", "periods": ("ALL_TIME", "LAST_MONTH")},
    {"game": "ARC Raiders", "brand_keys": ("42637bcb", "fps_esports"), "visual_class": "fps_shooter_gameplay", "role": "niche", "periods": ("ALL_TIME", "LAST_MONTH")},
    # Open-World / Sandbox Gaming (positive for open_world_sandbox & speed gaming)
    {"game": "Grand Theft Auto V", "brand_keys": ("open_world_sandbox", "a271b3cb"), "visual_class": "open_world_sandbox_gaming", "role": "niche", "periods": ("ALL_TIME", "LAST_MONTH")},
    {"game": "Minecraft", "brand_keys": ("open_world_sandbox",), "visual_class": "open_world_sandbox_gaming", "role": "niche", "periods": ("ALL_TIME", "LAST_MONTH")},
    {"game": "Roblox", "brand_keys": ("open_world_sandbox",), "visual_class": "open_world_sandbox_gaming", "role": "niche", "periods": ("ALL_TIME", "LAST_MONTH")},
    {"game": "ELDEN RING", "brand_keys": ("open_world_sandbox",), "visual_class": "open_world_sandbox_gaming", "role": "niche", "periods": ("ALL_TIME", "LAST_MONTH")},
    {"game": "Red Dead Redemption 2", "brand_keys": ("open_world_sandbox",), "visual_class": "open_world_sandbox_gaming", "role": "niche", "periods": ("ALL_TIME",)},
    # Mobile MOBA / Fighting (positive for mobile_moba & unseen_mcoc_fighting)
    {"game": "Mobile Legends: Bang Bang", "brand_keys": ("mobile_moba",), "visual_class": "mobile_fighting_moba_gaming", "role": "niche", "periods": ("ALL_TIME", "LAST_MONTH")},
    {"game": "PUBG Mobile", "brand_keys": ("mobile_moba",), "visual_class": "mobile_fighting_moba_gaming", "role": "niche", "periods": ("ALL_TIME", "LAST_MONTH")},
    {"game": "Brawl Stars", "brand_keys": ("mobile_moba",), "visual_class": "mobile_fighting_moba_gaming", "role": "niche", "periods": ("ALL_TIME", "LAST_MONTH")},
    {"game": "Garena Free Fire", "brand_keys": ("mobile_moba",), "visual_class": "mobile_fighting_moba_gaming", "role": "niche", "periods": ("ALL_TIME",)},
    {"game": "TEKKEN 8", "brand_keys": ("unseen_mcoc_fighting",), "visual_class": "mobile_fighting_moba_gaming", "role": "niche", "periods": ("ALL_TIME", "LAST_MONTH")},
    {"game": "Street Fighter 6", "brand_keys": ("unseen_mcoc_fighting",), "visual_class": "mobile_fighting_moba_gaming", "role": "niche", "periods": ("ALL_TIME", "LAST_MONTH")},
    {"game": "Marvel Contest of Champions", "brand_keys": ("unseen_mcoc_fighting",), "visual_class": "mobile_fighting_moba_gaming", "role": "niche", "periods": ("ALL_TIME",)},
    # Sports / Debate (positive for f3a1aa5a G2GChannel)
    {"game": "Sports", "brand_keys": ("f3a1aa5a",), "visual_class": "sports_debate_highlights", "role": "niche", "periods": ("ALL_TIME", "LAST_MONTH", "LAST_WEEK")},
    {"game": "NBA 2K25", "brand_keys": ("f3a1aa5a",), "visual_class": "sports_debate_highlights", "role": "niche", "periods": ("ALL_TIME", "LAST_MONTH")},
    {"game": "Madden NFL 25", "brand_keys": ("f3a1aa5a",), "visual_class": "sports_debate_highlights", "role": "niche", "periods": ("ALL_TIME", "LAST_MONTH")},
    {"game": "EA Sports FC 25", "brand_keys": ("f3a1aa5a",), "visual_class": "sports_debate_highlights", "role": "niche", "periods": ("ALL_TIME",)},
    # IRL / Travel / Streamer (positive for a271b3cb Speed Expedia)
    {"game": "Travel & Outdoors", "brand_keys": ("a271b3cb",), "visual_class": "irl_travel_vlog", "role": "niche", "periods": ("ALL_TIME", "LAST_MONTH", "LAST_WEEK")},
    {"game": "IRL", "brand_keys": ("a271b3cb",), "visual_class": "irl_travel_vlog", "role": "niche", "periods": ("ALL_TIME", "LAST_MONTH")},
    {"game": "Just Chatting", "brand_keys": ("a271b3cb",), "visual_class": "streamer_facecam_gaming", "role": "niche", "periods": ("ALL_TIME", "LAST_MONTH")},
    {"game": "Overwatch 2", "brand_keys": ("42637bcb", "fps_esports"), "visual_class": "fps_shooter_gameplay", "role": "niche", "periods": ("ALL_TIME", "LAST_MONTH")},
    {"game": "Call of Duty: Black Ops 6", "brand_keys": ("42637bcb", "fps_esports"), "visual_class": "fps_shooter_gameplay", "role": "niche", "periods": ("ALL_TIME", "LAST_MONTH")},
    {"game": "League of Legends", "brand_keys": ("mobile_moba",), "visual_class": "mobile_fighting_moba_gaming", "role": "niche", "periods": ("ALL_TIME", "LAST_MONTH")},
    # Non-VTuber Anime / Gacha (HARD NEGATIVE / VETO for VTubers!)
    {"game": "Genshin Impact", "brand_keys": (), "visual_class": "non_vtuber_anime_art", "role": "non_vtuber_anime", "periods": ("ALL_TIME", "LAST_MONTH")},
    {"game": "Honkai: Star Rail", "brand_keys": (), "visual_class": "non_vtuber_anime_art", "role": "non_vtuber_anime", "periods": ("ALL_TIME", "LAST_MONTH")},
    {"game": "Zenless Zone Zero", "brand_keys": (), "visual_class": "non_vtuber_anime_art", "role": "non_vtuber_anime", "periods": ("ALL_TIME",)},
    {"game": "Wuthering Waves", "brand_keys": (), "visual_class": "non_vtuber_anime_art", "role": "non_vtuber_anime", "periods": ("ALL_TIME",)},
    {"game": "Blue Archive", "brand_keys": (), "visual_class": "non_vtuber_anime_art", "role": "non_vtuber_anime", "periods": ("ALL_TIME",)},
    # Off-niche / Lifestyle / Food / Fitness / Pets / Beauty / Cosplay (HARD VETO!)
    {"game": "Food & Drink", "brand_keys": (), "visual_class": "off_niche_lifestyle_pets_food", "role": "off_niche", "periods": ("ALL_TIME", "LAST_MONTH")},
    {"game": "Fitness & Health", "brand_keys": (), "visual_class": "off_niche_lifestyle_pets_food", "role": "off_niche", "periods": ("ALL_TIME", "LAST_MONTH")},
    {"game": "Animals, Aquariums, and Zoos", "brand_keys": (), "visual_class": "off_niche_lifestyle_pets_food", "role": "off_niche", "periods": ("ALL_TIME", "LAST_MONTH")},
    {"game": "Beauty & Body Art", "brand_keys": (), "visual_class": "cosplay_live_action", "role": "cosplay_or_beauty", "periods": ("ALL_TIME", "LAST_MONTH")},
    {"game": "ASMR", "brand_keys": (), "visual_class": "cosplay_live_action", "role": "cosplay_or_beauty", "periods": ("ALL_TIME", "LAST_MONTH")},
    {"game": "Talk Shows & Podcasts", "brand_keys": (), "visual_class": "off_niche_lifestyle_pets_food", "role": "off_niche", "periods": ("ALL_TIME", "LAST_MONTH")},
    {"game": "Special Events", "brand_keys": (), "visual_class": "tiktok_shop_product_ad", "role": "off_niche", "periods": ("ALL_TIME",)},
    {"game": "Art", "brand_keys": (), "visual_class": "non_vtuber_anime_art", "role": "off_niche", "periods": ("ALL_TIME", "LAST_MONTH")},
    {"game": "Music", "brand_keys": (), "visual_class": "off_niche_lifestyle_pets_food", "role": "off_niche", "periods": ("ALL_TIME", "LAST_MONTH")},
    {"game": "Makers & Crafting", "brand_keys": (), "visual_class": "cosplay_live_action", "role": "cosplay_or_beauty", "periods": ("ALL_TIME", "LAST_MONTH")},
    {"game": "Science & Technology", "brand_keys": (), "visual_class": "off_niche_lifestyle_pets_food", "role": "off_niche", "periods": ("ALL_TIME",)},
    {"game": "Politics", "brand_keys": (), "visual_class": "off_niche_lifestyle_pets_food", "role": "off_niche", "periods": ("ALL_TIME",)},
)

# Direct Twitch broadcasters for high-signal brand/niche/unseen clips
TWITCH_CHANNEL_SPECS: tuple[dict[str, Any], ...] = (
    # VTubers (known brand a3fbbea9)
    {"login": "suisei_hololive", "brand_keys": ("a3fbbea9",), "visual_class": "vtuber_avatar", "role": "niche"},
    {"login": "usadapekora_hololive", "brand_keys": ("a3fbbea9",), "visual_class": "vtuber_avatar", "role": "niche"},
    {"login": "kobo_kanaeru", "brand_keys": ("a3fbbea9",), "visual_class": "vtuber_avatar", "role": "niche"},
    # Indie EN VTubers (unseen holdout brand!)
    {"login": "ironmouse", "brand_keys": ("unseen_indie_vtuber_en",), "visual_class": "vtuber_avatar", "role": "niche"},
    {"login": "shylily", "brand_keys": ("unseen_indie_vtuber_en",), "visual_class": "vtuber_avatar", "role": "niche"},
    {"login": "filian", "brand_keys": ("unseen_indie_vtuber_en",), "visual_class": "vtuber_avatar", "role": "niche"},
    {"login": "vedal987", "brand_keys": ("unseen_indie_vtuber_en",), "visual_class": "vtuber_avatar", "role": "niche"},
    {"login": "chibidoki", "brand_keys": ("unseen_indie_vtuber_en",), "visual_class": "vtuber_avatar", "role": "niche"},
    {"login": "zentreya", "brand_keys": ("unseen_indie_vtuber_en",), "visual_class": "vtuber_avatar", "role": "niche"},
    {"login": "dokibird", "brand_keys": ("unseen_indie_vtuber_en",), "visual_class": "vtuber_avatar", "role": "niche"},
    {"login": "henyathegenius", "brand_keys": ("unseen_indie_vtuber_en",), "visual_class": "vtuber_avatar", "role": "niche"},
    # Timmy & FPS
    {"login": "skiimasktimmy", "brand_keys": ("42637bcb", "fps_esports"), "visual_class": "fps_shooter_gameplay", "role": "niche"},
    {"login": "jynxzi", "brand_keys": ("42637bcb", "fps_esports"), "visual_class": "streamer_facecam_gaming", "role": "niche"},
    # Speed & IRL/Streamer
    {"login": "kaicenat", "brand_keys": ("a271b3cb",), "visual_class": "streamer_facecam_gaming", "role": "niche"},
    {"login": "adinross", "brand_keys": ("a271b3cb",), "visual_class": "streamer_facecam_gaming", "role": "niche"},
    # G2G Sports
    {"login": "theg2gchannel", "brand_keys": ("f3a1aa5a",), "visual_class": "sports_debate_highlights", "role": "niche"},
)

# Public YouTube Atom RSS channels (15 videos + thumbnails per channel, zero API key)
YOUTUBE_RSS_SPECS: tuple[dict[str, Any], ...] = (
    # Hololive VTubers (a3fbbea9)
    {"channel_id": "UCJFZiqLMntJufDCHc6bQixg", "brand_keys": ("a3fbbea9",), "visual_class": "vtuber_avatar", "role": "niche", "label": "hololive"},
    {"channel_id": "UCotXwY6s8pWmuWd_snKYjhg", "brand_keys": ("a3fbbea9",), "visual_class": "vtuber_avatar", "role": "niche", "label": "hololive_en"},
    {"channel_id": "UCfrWoRGlawPQDQxxeIDRP0Q", "brand_keys": ("a3fbbea9",), "visual_class": "vtuber_avatar", "role": "niche", "label": "hololive_id"},
    {"channel_id": "UCL_qhgtOy0dy1Agp8vkySQg", "brand_keys": ("a3fbbea9",), "visual_class": "vtuber_avatar", "role": "niche", "label": "moricalliope"},
    {"channel_id": "UCHsx4Hqa-1ORjQTh9TYDhww", "brand_keys": ("a3fbbea9",), "visual_class": "vtuber_avatar", "role": "niche", "label": "takanashikiara"},
    {"channel_id": "UCMwGHR0BTZuLsmjY_NT5Pwg", "brand_keys": ("a3fbbea9",), "visual_class": "vtuber_avatar", "role": "niche", "label": "ninomaeinanis"},
    {"channel_id": "UCoSrY_IQQVpmIRZ9Xf-y93g", "brand_keys": ("a3fbbea9",), "visual_class": "vtuber_avatar", "role": "niche", "label": "gawrgura"},
    {"channel_id": "UCmbs8T6MWqUHP1tIQvSgKrg", "brand_keys": ("a3fbbea9",), "visual_class": "vtuber_avatar", "role": "niche", "label": "ourokronii"},
    {"channel_id": "UCgmPnx-EEeOrZSg5Tiw7ZRQ", "brand_keys": ("a3fbbea9",), "visual_class": "vtuber_avatar", "role": "niche", "label": "hakosbaelz"},
    {"channel_id": "UC9p_lqQ0FEDz327Vgf5JwqA", "brand_keys": ("a3fbbea9",), "visual_class": "vtuber_avatar", "role": "niche", "label": "kosekibijou"},
    {"channel_id": "UCt9H_RpQzhxzlyBxFqrdHqA", "brand_keys": ("a3fbbea9",), "visual_class": "vtuber_avatar", "role": "niche", "label": "fuwamoco"},
    {"channel_id": "UC_sFNM0z0MWm9A6WlKPuMMg", "brand_keys": ("a3fbbea9",), "visual_class": "vtuber_avatar", "role": "niche", "label": "nerissaravencroft"},
    {"channel_id": "UCjLEmnpCNeisMxy134KPwWw", "brand_keys": ("a3fbbea9",), "visual_class": "vtuber_avatar", "role": "niche", "label": "kobokanaeru"},
    {"channel_id": "UCYz_5n-uDuChHtLo7My1HnQ", "brand_keys": ("a3fbbea9",), "visual_class": "vtuber_avatar", "role": "niche", "label": "kureijiollie"},
    {"channel_id": "UCTvHWSfBZgtxE4sILOaurIQ", "brand_keys": ("a3fbbea9",), "visual_class": "vtuber_avatar", "role": "niche", "label": "vestiazeta"},
    {"channel_id": "UCZLZ8Jjx_RN2CXloOmgTHVg", "brand_keys": ("a3fbbea9",), "visual_class": "vtuber_avatar", "role": "niche", "label": "kaelakovalskia"},
    {"channel_id": "UC5CwaMl1eIgY8h02uZw7u8A", "brand_keys": ("a3fbbea9",), "visual_class": "vtuber_avatar", "role": "niche", "label": "hoshimachisuisei"},
    {"channel_id": "UC1DCedRgGHBdm81E1llLhOQ", "brand_keys": ("a3fbbea9",), "visual_class": "vtuber_avatar", "role": "niche", "label": "usadapekora"},
    {"channel_id": "UCCzUftO8KOVkV4wQG1vkUvg", "brand_keys": ("a3fbbea9",), "visual_class": "vtuber_avatar", "role": "niche", "label": "houshoumarine"},
    {"channel_id": "UC-hM6YJuNYVAmUWxeIr9FeA", "brand_keys": ("a3fbbea9",), "visual_class": "vtuber_avatar", "role": "niche", "label": "sakuramiko"},
    {"channel_id": "UCdn5BQ06XqgXoAxIhbqw5Rg", "brand_keys": ("a3fbbea9",), "visual_class": "vtuber_avatar", "role": "niche", "label": "shirakamifubuki"},
    # Streamers / Gaming / Speed / Timmy / G2G
    {"channel_id": "UCWsDFcIhY2DBi3GB5uykGXA", "brand_keys": ("a271b3cb",), "visual_class": "irl_travel_vlog", "role": "niche", "label": "ishowspeed"},
    {"channel_id": "UCvC4D8onUfXzvjTOM-dBfEA", "brand_keys": ("f3a1aa5a",), "visual_class": "sports_debate_highlights", "role": "off_niche", "label": "marvel_movies"},
    {"channel_id": "UCWJ2lWNubArHWmf3FIHbfcQ", "brand_keys": ("f3a1aa5a",), "visual_class": "sports_debate_highlights", "role": "niche", "label": "nba"},
    {"channel_id": "UCDVYQ4Zhbm3S2dlz7P1GBDg", "brand_keys": ("f3a1aa5a",), "visual_class": "sports_debate_highlights", "role": "niche", "label": "nfl"},
    {"channel_id": "UCiWLfSweyRNmLpgEHekhoAg", "brand_keys": ("f3a1aa5a",), "visual_class": "sports_debate_highlights", "role": "niche", "label": "espn"},
    {"channel_id": "UCjiXtODGCCulmhwypZAWSag", "brand_keys": ("42637bcb", "fps_esports"), "visual_class": "streamer_facecam_gaming", "role": "niche", "label": "jynxzi"},
    {"channel_id": "UCIPPMRA040LQr5QPyJEbmXA", "brand_keys": ("open_world_sandbox",), "visual_class": "open_world_sandbox_gaming", "role": "niche", "label": "mrbeastgaming"},
    # Unseen Holdout: Indonesian Gaming (Windah Basudara, MiawAug, Jess No Limit)
    {"channel_id": "UCoIiiHof6BJ85PLu7segNlA", "brand_keys": ("unseen_id_gaming",), "visual_class": "streamer_facecam_gaming", "role": "niche", "label": "windahbasudara"},
    {"channel_id": "UC3J4Q1grz46bdJ7NJLd4DGw", "brand_keys": ("unseen_id_gaming",), "visual_class": "streamer_facecam_gaming", "role": "niche", "label": "miawaug"},
    {"channel_id": "UCvh1at6xpV1ytYOAzxmqUsA", "brand_keys": ("unseen_id_gaming",), "visual_class": "mobile_fighting_moba_gaming", "role": "niche", "label": "jessnolimit"},
    # Unseen Holdout: MCOC Mobile Fighting
    {"channel_id": "UCRk3S88C_aH0V2fC39q4sQw", "brand_keys": ("unseen_mcoc_fighting",), "visual_class": "mobile_fighting_moba_gaming", "role": "niche", "label": "mcoc_official"},
    {"channel_id": "UCiA6H7_a4x4f_8K0A2f6gZg", "brand_keys": ("unseen_mcoc_fighting",), "visual_class": "mobile_fighting_moba_gaming", "role": "niche", "label": "mcoc_community"},
    # Off-niche & Cosplay / Shopping channels (Cooking, Pets, Fitness, Cosplay, Unboxing/Ads)
    {"channel_id": "UCJHA_jMfCvEnv-3kRjTCQXw", "brand_keys": (), "visual_class": "off_niche_lifestyle_pets_food", "role": "off_niche", "label": "babish_cooking"},
    {"channel_id": "UCbpMy0Fg74eXXkvxJrtEn3w", "brand_keys": (), "visual_class": "off_niche_lifestyle_pets_food", "role": "off_niche", "label": "bonappetit"},
    {"channel_id": "UCe0TLA0EsQbE-MjuHXevj2A", "brand_keys": (), "visual_class": "off_niche_lifestyle_pets_food", "role": "off_niche", "label": "athleanx_fitness"},
    {"channel_id": "UCBJycsmduvYEL83R_U4JriQ", "brand_keys": (), "visual_class": "tiktok_shop_product_ad", "role": "off_niche", "label": "mkbhd_tech"},
    {"channel_id": "UCsTcErHg8oDvUnTzoqsYeNw", "brand_keys": (), "visual_class": "tiktok_shop_product_ad", "role": "off_niche", "label": "unboxtherapy"},
    {"channel_id": "UCmD6qP99S5oH0uW5-T6bTFA", "brand_keys": (), "visual_class": "cosplay_live_action", "role": "cosplay", "label": "kamuicosplay"},
    {"channel_id": "UCb31gHH68cEkjubyhYUcybw", "brand_keys": (), "visual_class": "cosplay_live_action", "role": "cosplay", "label": "alysontabbitha"},
    {"channel_id": "UC-lHJZR3Gqxm24_Vd_AJ5Yw", "brand_keys": (), "visual_class": "off_niche_lifestyle_pets_food", "role": "off_niche", "label": "daily_lifestyle"},
)

# Realistic hard-negative traps: cosplay, TikTok Shop ads, homonym traps (holo nails, speed limit, timmy puppy)
CURATED_HARD_NEGATIVES: tuple[dict[str, Any], ...] = (
    # TikTok Shop & Sponsored Ads (including gaming-keyword ads to test ad veto!)
    {"author": "shopdeals_official", "caption": "Link in yellow basket! 60% off viral RGB gaming chair today only #tiktokshop #fyp #deal #sponsored", "audio": "Promoted Music", "bucket": "negative_ad", "ad": 1, "quality": 0, "visual_class": "tiktok_shop_product_ad"},
    {"author": "flashcart_id", "caption": "Checkout keranjang kuning sekarang! Promo headset gaming murah meriah gratis ongkir #tiktokshop #promo #diskon", "audio": "Sponsored Sound", "bucket": "negative_ad", "ad": 1, "quality": 0, "visual_class": "tiktok_shop_product_ad"},
    {"author": "glowskin_shop", "caption": "This vitamin C serum sold out 3 times in TikTok Shop! Tap shop now below #ad #paidpartnership #skincare", "audio": "Original Sound - glowskin_shop", "bucket": "negative_ad", "ad": 1, "quality": 0, "visual_class": "tiktok_shop_product_ad"},
    {"author": "techgadgetfinds", "caption": "Stop scrolling! Get this magnetic phone cooler for PUBG and MLBB 50% off in the orange cart #tiktokmademebuyit #affiliate", "audio": "Promoted Sound", "bucket": "negative_ad", "ad": 1, "quality": 0, "visual_class": "tiktok_shop_product_ad"},
    {"author": "animefig_store", "caption": "Restock alert! Hololive acrylic stands & plushies buy 2 get 1 free tap yellow bag link in bio #shopnow #ad", "audio": "Shop Promo", "bucket": "negative_ad", "ad": 1, "quality": 0, "visual_class": "tiktok_shop_product_ad"},
    {"author": "sneakerdrop_promo", "caption": "NBA jersey flash sale limited stock use code HOOPS20 tap shop link below #sponsored #tiktokshop", "audio": "Promoted Audio", "bucket": "negative_ad", "ad": 1, "quality": 0, "visual_class": "tiktok_shop_product_ad"},
    {"author": "travelbundle_ads", "caption": "Sponsored: Book cheap flights and hotels with our partner app today! Install now for $50 voucher #ad #traveldeals", "audio": "Sponsored", "bucket": "negative_ad", "ad": 1, "quality": 0, "visual_class": "tiktok_shop_product_ad"},
    {"author": "keyboard_drop_co", "caption": "Paid partnership: Hall-effect rapid trigger keyboard for Valorant players — click the yellow cart before deal ends!", "audio": "Original Sound", "bucket": "negative_ad", "ad": 1, "quality": 0, "visual_class": "tiktok_shop_product_ad"},
    {"author": "energy_drink_promo", "caption": "Use creator code SAVE30 at checkout for zero-sugar gaming hydration #sponsored #ad #linkinbio", "audio": "Promoted Sound", "bucket": "negative_ad", "ad": 1, "quality": 0, "visual_class": "tiktok_shop_product_ad"},
    {"author": "cosplay_wig_mart", "caption": "Order your anime convention wig now! Free shipping on TikTok Shop yellow basket #cosplayshop #ad", "audio": "Shop Audio", "bucket": "negative_ad", "ad": 1, "quality": 0, "visual_class": "tiktok_shop_product_ad"},
    # Cosplay & Non-VTuber Anime Traps (precision veto for VTubers!)
    {"author": "cosplay_hana", "caption": "My Sakura Miko cosplay makeup transformation for Anime Expo! Wig styling tutorial #cosplay #animeexpo #costest", "audio": "Original Sound", "bucket": "negative_cosplay", "ad": 0, "quality": 1, "visual_class": "cosplay_live_action"},
    {"author": "rin_cosplays", "caption": "POV trying on Gawr Gura shark hoodie cosplay irl at Comic Con #cosplayer #irlcosplay #convention", "audio": "Trending Audio", "bucket": "negative_cosplay", "ad": 0, "quality": 1, "visual_class": "cosplay_live_action"},
    {"author": "holo_nailstudio", "caption": "Holographic chrome holo nails tutorial with silver cat eye gel polish #holonails #nailart #manicure", "audio": "Chill LoFi", "bucket": "negative_off_niche", "ad": 0, "quality": 1, "visual_class": "off_niche_lifestyle_pets_food"},
    {"author": "genshin_edits_daily", "caption": "Hu Tao and Furina spiral abyss showcase C6R5 build #genshinimpact #hoyoverse #animeedit", "audio": "Phonk Remix", "bucket": "negative_off_niche", "ad": 0, "quality": 1, "visual_class": "non_vtuber_anime_art"},
    {"author": "bluearchive_clips", "caption": "Asuna and Shiroko lobby animation live2d wallpaper #bluearchive #gacha #anime", "audio": "OST", "bucket": "negative_off_niche", "ad": 0, "quality": 1, "visual_class": "non_vtuber_anime_art"},
    {"author": "fate_grand_edits", "caption": "Artoria Pendragon Noble Phantasm animation 4K AMV #fate #anime #amv", "audio": "Anime OST", "bucket": "negative_off_niche", "ad": 0, "quality": 1, "visual_class": "non_vtuber_anime_art"},
    # Homonym Off-Niche Traps (speed, timmy, g2g, holo, clutch)
    {"author": "highway_dashcam", "caption": "Truck ignores speed limit on wet highway and almost misses the exit #dashcam #driving #cars", "audio": "Road Noise", "bucket": "negative_off_niche", "ad": 0, "quality": 1, "visual_class": "off_niche_lifestyle_pets_food"},
    {"author": "golden_timmy_pup", "caption": "Timmy the golden retriever puppy steals a sock and refuses to drop it #dogs #puppy #cute #pets", "audio": "Funny Dog Sound", "bucket": "negative_off_niche", "ad": 0, "quality": 1, "visual_class": "off_niche_lifestyle_pets_food"},
    {"author": "luxury_handbags", "caption": "Unboxing a vintage leather evening clutch bag for wedding season #fashion #ootd #handbag", "audio": "Aesthetic Piano", "bucket": "negative_off_niche", "ad": 0, "quality": 1, "visual_class": "off_niche_lifestyle_pets_food"},
    {"author": "quick_home_meals", "caption": "15-minute crispy garlic butter salmon recipe for busy weeknights #cooking #recipe #foodie #dinner", "audio": "Kitchen ASMR", "bucket": "negative_off_niche", "ad": 0, "quality": 1, "visual_class": "off_niche_lifestyle_pets_food"},
    {"author": "morning_pilates", "caption": "10 minute core and glute pilates routine no equipment needed #fitness #workout #wellness", "audio": "Upbeat Pop", "bucket": "negative_off_niche", "ad": 0, "quality": 1, "visual_class": "off_niche_lifestyle_pets_food"},
    {"author": "cat_cafe_tokyo", "caption": "Sleepy Scottish Fold kitten falls asleep in a teacup #cats #kitten #animals #cute", "audio": "Cute Music", "bucket": "negative_off_niche", "ad": 0, "quality": 1, "visual_class": "off_niche_lifestyle_pets_food"},
    {"author": "crypto_signals_vip", "caption": "DM me READY for 10x altcoin trading signals guaranteed profit daily #crypto #forex #passiveincome #ad", "audio": "Motivation Speech", "bucket": "negative_ad", "ad": 1, "quality": 0, "visual_class": "tiktok_shop_product_ad"},
    {"author": "blank_screen_bot", "caption": "Loading... please wait", "audio": "", "bucket": "negative_off_niche", "ad": 0, "quality": 0, "visual_class": "blank_text_screen_or_ui"},
)

# Realistic caption-sparse positive phrases & keyword-strip patterns (for authentic sparse training/eval)
_EXPLICIT_STRIP_PATTERNS: dict[str, re.Pattern[str]] = {
    "a3fbbea9": re.compile(
        r"\b(?:vtubers?|vtubing|hololive|nijisanji|holoen|holojp|holoid|vshojo|envtuber|jpvtuber|idvtuber|holomem|holostars)\b",
        re.I,
    ),
    "42637bcb": re.compile(
        r"\b(?:skiimasktimmy|skiimask|timmy|extraction\s+shooter|pistol\s+only|valorant|rainbow\s+six|siege|tarkov|fps|gaming|gamer|twitch|streamer)\b",
        re.I,
    ),
    "a271b3cb": re.compile(
        r"\b(?:ishowspeed|ishow\s+speed|speed|expedia|kai\s+cenat|kaicenat|adin\s+ross|gaming|gamer|twitch|streamer)\b",
        re.I,
    ),
    "f3a1aa5a": re.compile(
        r"\b(?:g2g|g2g\s+channel|theg2gchannel|grind\s+to\s+glory|nba|nfl|college\s+football|boxing|sports\s+debate|watch\s+party)\b",
        re.I,
    ),
    "fps_esports": re.compile(
        r"\b(?:valorant|rainbow\s+six|r6|siege|tarkov|apex|cs2|csgo|warzone|fortnite|fps|gaming|gamer|twitch|esports)\b",
        re.I,
    ),
    "open_world_sandbox": re.compile(
        r"\b(?:minecraft|roblox|gta\s*v|gta\s*rp|elden\s+ring|red\s+dead|gaming|gamer|twitch)\b",
        re.I,
    ),
    "mobile_moba": re.compile(
        r"\b(?:mobile\s+legends|mlbb|pubg\s+mobile|free\s+fire|brawl\s+stars|gaming|gamer|esports)\b",
        re.I,
    ),
    "unseen_mcoc_fighting": re.compile(
        r"\b(?:mcoc|marvel\s+contest\s+of\s+champions|tekken\s*8|street\s+fighter\s*6|kabam)\b",
        re.I,
    ),
    "unseen_id_gaming": re.compile(
        r"\b(?:windah\s+basudara|miawaug|jess\s+no\s+limit|brandonkent|mlbb|roblox|valorant|gaming)\b",
        re.I,
    ),
    "unseen_indie_vtuber_en": re.compile(
        r"\b(?:vtuber|vtubers|envtuber|live2d|ironmouse|shylily|filian|vedal|dokibird|chibidoki|zentreya)\b",
        re.I,
    ),
}

_AD_TEXT_REGEX = re.compile(
    r"(?:\btiktok\s*shop\b|\byellow\s+(?:basket|cart|bag)\b|\bkeranjang\s+kuning\b|\bpaid\s+partnership\b|"
    r"\bsponsored\b|\bshop\s+now\b|\buse\s+code\b|\bdiscount\s+code\b|\baffiliate\b|\b#ad\b|"
    r"\b50%\s*off\b|\b60%\s*off\b|\bgratis\s+ongkir\b|\bfree\s+shipping\b|\blink\s+in\s+bio\s+to\s+buy\b)",
    re.I,
)
_COSPLAY_TEXT_REGEX = re.compile(
    r"(?:\bcosplay(?:er|ing|s)?\b|\bcostest\b|\bwig\s+styling\b|\banime\s+expo\s+cosplay\b|\birl\s+cosplay\b)",
    re.I,
)


# ---------------------------------------------------------------------------
# Local Read-Only Harvesters (ZERO ADB)
# ---------------------------------------------------------------------------

def _safe_load_ui_dump(path: Path) -> list[Any]:
    from robotapp.warmup.nichebench import load_dump
    try:
        return load_dump(path) or []
    except Exception:
        return []


def harvest_local_robotapp(robotapp_data_dir: Path) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Harvest real local feed items from nichebench/, s11-2026-12-14/, sst-tmp/, s3b-bench/, and shots/."""
    text_items: list[dict[str, Any]] = []
    vision_items: list[dict[str, Any]] = []
    if not robotapp_data_dir.is_dir():
        return text_items, vision_items

    from robotapp.warmup import creators
    from robotapp.warmup.base import filter_app_elements
    from robotapp.warmup.niche_extract import extract_niche_signals

    seen_local: set[tuple[str, str, str]] = set()

    # 1. nichebench screen-*.json + s11-2026-12-14 read-*.json
    dump_sources: list[tuple[str, Path]] = []
    nb_dir = robotapp_data_dir / "nichebench"
    if nb_dir.is_dir():
        for p in sorted(nb_dir.rglob("screen-*.json")):
            dump_sources.append(("local_nichebench", p))
    s11_dir = robotapp_data_dir / "s11-2026-12-14"
    if s11_dir.is_dir():
        for p in sorted(s11_dir.rglob("read-*.json")):
            dump_sources.append(("local_s11", p))

    for src_name, p in dump_sources:
        low = str(p).lower()
        plat = "instagram" if ("instagram" in low or "ig-" in low or "igfeed" in low) else (
            "youtube" if ("youtube" in low or "yt-" in low) else "tiktok"
        )
        els = _safe_load_ui_dump(p)
        if not els:
            continue
        app_els = filter_app_elements(els)
        sig = extract_niche_signals(plat, app_els)
        author = norm_handle(sig.primary_handle)
        caption = clean_text(sig.caption, 320)
        if not author and not caption and not sig.ocr_text:
            continue
        dedup_k = (plat, author, caption[:120].lower())
        if dedup_k in seen_local:
            continue
        seen_local.add(dedup_k)

        is_ad = any(str(h).lower().startswith("ad:") for h in sig.hints) or bool(_AD_TEXT_REGEX.search(caption))
        is_vt = bool(creators.is_niche(sig.text or caption, "vtubers", creator_handle=author, ocr_text=sig.ocr_text))
        is_neg_case = "igfeed1" in low or "igfeed2" in low
        niche_brand_keys = ("a3fbbea9",) if (is_vt and not is_ad and not is_neg_case) else ()
        role = "ad" if is_ad else ("niche" if niche_brand_keys else "off_niche")
        text_items.append({
            "platform": plat,
            "author": author,
            "display_name": clean_text(sig.display_name, 80),
            "caption": caption,
            "audio": clean_text(sig.audio, 100),
            "search_topic": clean_text(sig.search_topic, 80),
            "ocr_text": clean_text(sig.ocr_text, 180),
            "brand_keys": niche_brand_keys,
            "role": role,
            "source": src_name,
            "clip_id": p.stem,
        })

    # 2. sst-tmp/seedbench/*captions.jsonl & s3b-bench/*captions.jsonl
    for sub_name, src_name in (("sst-tmp/seedbench", "local_sst_seedbench"), ("s3b-bench", "local_s3b_bench")):
        sdir = robotapp_data_dir / sub_name
        if not sdir.is_dir():
            continue
        for jf in sorted(sdir.glob("*captions.jsonl")):
            low_f = jf.name.lower()
            plat = "instagram" if "instagram" in low_f else ("youtube" if "youtube" in low_f else "tiktok")
            for raw_line in jf.read_text(encoding="utf-8", errors="replace").splitlines():
                if not raw_line.strip():
                    continue
                try:
                    row = json.loads(raw_line)
                except json.JSONDecodeError:
                    continue
                creator = clean_text(str(row.get("creator") or ""), 80)
                caption = clean_text(re.sub(r"\s*\[item\s*#\d+\]\s*$", "", str(row.get("caption") or "")), 320)
                if not creator and not caption:
                    continue
                dedup_k = (plat, norm_handle(creator), caption[:120].lower())
                if dedup_k in seen_local:
                    continue
                seen_local.add(dedup_k)
                is_n = bool(row.get("is_niche"))
                is_ad = bool(_AD_TEXT_REGEX.search(caption))
                text_items.append({
                    "platform": plat,
                    "author": norm_handle(creator),
                    "display_name": creator,
                    "caption": caption,
                    "audio": "",
                    "search_topic": "",
                    "ocr_text": "",
                    "brand_keys": ("a3fbbea9",) if (is_n and not is_ad) else (),
                    "role": "ad" if is_ad else ("niche" if is_n else "off_niche"),
                    "source": src_name,
                    "clip_id": stable_hash_id(plat, creator, caption, length=12),
                })

    # 3. Local visual reference shots (for local offline eval only; never packed into Colab zip!)
    for folder, src_tag in (("s11-2026-12-14", "local_s11_png"), ("shots", "local_shots_png")):
        fdir = robotapp_data_dir / folder
        if not fdir.is_dir():
            continue
        for img_p in sorted(fdir.rglob("*.png"))[:120]:
            stem = img_p.stem.lower()
            if any(tok in stem for tok in ("debug", "dbg", "diag", "nfp", "check", "leakcheck", "after-", "google")):
                vcls = "blank_text_screen_or_ui"
                bkey = "a3fbbea9"
                niche_lbl = 0
                veto = True
            elif "speed" in stem:
                vcls = "irl_travel_vlog"
                bkey = "a271b3cb"
                niche_lbl = 1
                veto = False
            elif "timmy" in stem:
                vcls = "fps_shooter_gameplay"
                bkey = "42637bcb"
                niche_lbl = 1
                veto = False
            else:
                vcls = "blank_text_screen_or_ui"
                bkey = "a3fbbea9"
                niche_lbl = 0
                veto = True
            vision_items.append({
                "local_path": str(img_p),
                "image_url": "",
                "brand_key": bkey,
                "visual_class": vcls,
                "niche_label": niche_lbl,
                "is_veto": veto,
                "source": src_tag,
                "author": f"local_{img_p.parent.name}",
                "caption_hint": img_p.stem,
                "platform": "instagram" if "ig" in stem or "instagram" in stem else ("youtube" if "yt" in stem or "youtube" in stem else "tiktok"),
                "already_cropped": False,
            })

    return text_items, vision_items


def harvest_local_clipmaker(clipmaker_data_dir: Path) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Harvest real rows from ClipMaker/data/warmup.db (?mode=ro) and ClipMaker VOD clips/frames."""
    text_items: list[dict[str, Any]] = []
    vision_items: list[dict[str, Any]] = []
    if not clipmaker_data_dir.is_dir():
        return text_items, vision_items

    # 1. warmup.db strictly read-only via SQLite URI ?mode=ro
    db_path = clipmaker_data_dir / "warmup.db"
    if db_path.is_file():
        con = sqlite3.connect(db_path.as_uri() + "?mode=ro", uri=True)
        try:
            cur = con.cursor()
            # Map brand_id -> brand_key (excluding off-limits GTA 6)
            brand_id_to_key: dict[str, str] = {}
            for bid, bname, _kind, _niche in cur.execute("SELECT id, name, kind, niche FROM brands").fetchall():
                if is_off_limits_brand_ref(str(bid)) or is_off_limits_brand_ref(str(bname)):
                    continue
                brand_id_to_key[str(bid).lower()] = str(bid).lower()[:8]

            # search_entries (691 rows across active non-off-limits brands)
            for bid, app, kind, text_val, status, reject_reason in cur.execute(
                "SELECT brand_id, app, kind, text, status, reject_reason FROM search_entries"
            ).fetchall():
                b_low = str(bid or "").lower()
                if b_low not in brand_id_to_key or is_off_limits_brand_ref(str(text_val or "")):
                    continue
                bkey = brand_id_to_key[b_low]
                txt = clean_text(str(text_val or ""), 200)
                if not txt or len(txt) < 3:
                    continue
                is_active = str(status or "").lower() == "active" and not str(reject_reason or "").strip()
                if kind == "creator":
                    author = norm_handle(txt)
                    caption = f"{txt} stream highlights and clips"
                else:
                    author = ""
                    caption = txt
                text_items.append({
                    "platform": str(app or "youtube").lower() if str(app or "").lower() != "all" else "youtube",
                    "author": author,
                    "display_name": txt if kind == "creator" else "",
                    "caption": caption,
                    "audio": "",
                    "search_topic": txt,
                    "ocr_text": "",
                    "brand_keys": (bkey,) if is_active else (),
                    "role": "niche" if is_active else "off_niche",
                    "source": "local_warmup_db_search_entries",
                    "clip_id": stable_hash_id("se", bkey, txt, length=12),
                })

            # content_targets (391 rows)
            for plat, tkind, handle, niche_txt, disp, url in cur.execute(
                "SELECT platform, target_kind, author_handle, niche, display_name, url FROM content_targets"
            ).fetchall():
                h = norm_handle(str(handle or ""))
                d = clean_text(str(disp or ""), 80)
                n_txt = clean_text(str(niche_txt or ""), 280)
                if not h and not d and not n_txt:
                    continue
                if is_off_limits_brand_ref(f"{h} {d} {n_txt}"):
                    continue
                blob = f"{h} {d} {n_txt}".lower()
                bkeys: list[str] = []
                if any(k in blob for k in ("vtuber", "hololive", "nijisanji", "shxtou", "doronsworld")):
                    bkeys.append("a3fbbea9")
                elif any(k in blob for k in ("jynxzi", "rainbow6", "siege", "timmy", "pubg", "valorant", "fps", "esports")):
                    bkeys.extend(["42637bcb", "fps_esports"])
                elif any(k in blob for k in ("speed", "kaicenat", "adin")):
                    bkeys.append("a271b3cb")
                elif any(k in blob for k in ("g2g", "nba", "nfl", "boxing")):
                    bkeys.append("f3a1aa5a")
                text_items.append({
                    "platform": str(plat or "youtube").lower(),
                    "author": h,
                    "display_name": d,
                    "caption": n_txt or f"{d or h} {tkind}",
                    "audio": "",
                    "search_topic": "",
                    "ocr_text": "",
                    "brand_keys": tuple(bkeys),
                    "role": "niche" if bkeys else "off_niche",
                    "source": "local_warmup_db_content_targets",
                    "clip_id": stable_hash_id("ct", str(url or ""), h, n_txt, length=12),
                })

            # uploads (107 real posted clips with titles/captions!)
            for plat, title, caption in cur.execute(
                "SELECT platform, title, caption FROM uploads WHERE title IS NOT NULL OR caption IS NOT NULL"
            ).fetchall():
                cap = clean_text(f"{title or ''} {caption or ''}", 320)
                if not cap or is_off_limits_brand_ref(cap):
                    continue
                low = cap.lower()
                bkeys = []
                if "skiimasktimmy" in low or "timmy" in low:
                    bkeys.append("42637bcb")
                elif "g2g" in low or "theg2gchannel" in low:
                    bkeys.append("f3a1aa5a")
                elif "ishowspeed" in low or "expedia" in low:
                    bkeys.append("a271b3cb")
                elif "vtuber" in low or "hololive" in low:
                    bkeys.append("a3fbbea9")
                if not bkeys:
                    continue
                text_items.append({
                    "platform": str(plat or "youtube").lower(),
                    "author": f"clipper_{bkeys[0]}",
                    "display_name": "",
                    "caption": cap,
                    "audio": "",
                    "search_topic": "",
                    "ocr_text": "",
                    "brand_keys": tuple(bkeys),
                    "role": "niche",
                    "source": "local_warmup_db_uploads",
                    "clip_id": stable_hash_id("up", str(plat), cap, length=12),
                })
        finally:
            con.close()

    # 2. ClipMaker VOD twitch_clips.json (real viewer-clipped titles from 40 VODs)
    for clip_file in sorted(clipmaker_data_dir.glob("*/twitch_clips.json")):
        vod_id = clip_file.parent.name
        try:
            rows = json.loads(clip_file.read_text(encoding="utf-8", errors="replace"))
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(rows, list):
            continue
        for idx, r in enumerate(rows[:40]):
            if not isinstance(r, dict):
                continue
            title = clean_text(str(r.get("title") or ""), 240)
            if not title or is_off_limits_brand_ref(title):
                continue
            low = title.lower()
            if any(k in low for k in ("nba", "nfl", "g2g", "fight", "boxing")):
                bkeys = ("f3a1aa5a",)
            elif any(k in low for k in ("speed", "expedia", "travel")):
                bkeys = ("a271b3cb",)
            elif any(k in low for k in ("vtuber", "hololive")):
                bkeys = ("a3fbbea9",)
            else:
                bkeys = ("42637bcb", "fps_esports")
            text_items.append({
                "platform": "tiktok",
                "author": f"vod_{vod_id}",
                "display_name": "",
                "caption": title,
                "audio": "",
                "search_topic": "",
                "ocr_text": "",
                "brand_keys": bkeys,
                "role": "niche",
                "source": "local_clipmaker_vod_clips",
                "clip_id": f"{vod_id}_{idx}",
            })

    # 3. ClipMaker local VOD frames (offline visual evaluation frames; never bundled raw)
    for vod_dir in sorted(clipmaker_data_dir.glob("twitch_*")):
        if not vod_dir.is_dir():
            continue
        imgs = [p for p in sorted(vod_dir.rglob("*.jpg"))[:6] if p.is_file()]
        for img_p in imgs:
            name_low = img_p.name.lower()
            if "f3a1aa5a" in name_low:
                bkey = "f3a1aa5a"
                vcls = "sports_debate_highlights"
            elif "a271b3cb" in name_low:
                bkey = "a271b3cb"
                vcls = "irl_travel_vlog"
            else:
                bkey = "42637bcb"
                vcls = "streamer_facecam_gaming"
            vision_items.append({
                "local_path": str(img_p),
                "image_url": "",
                "brand_key": bkey,
                "visual_class": vcls,
                "niche_label": 1,
                "is_veto": False,
                "source": "local_clipmaker_vod_frame",
                "author": f"vod_{vod_dir.name}",
                "caption_hint": img_p.stem,
                "platform": "youtube",
                "already_cropped": True,
            })

    return text_items, vision_items


# ---------------------------------------------------------------------------
# Free Public Harvesters (Twitch GQL, YouTube Atom RSS, HF Datasets Server)
# ---------------------------------------------------------------------------

def _twitch_gql_post(session: requests.Session, query: str, timeout: float = 12.0) -> dict[str, Any]:
    resp = session.post(
        TWITCH_GQL_URL,
        headers={"Client-ID": TWITCH_PUBLIC_CLIENT_ID, "User-Agent": USER_AGENT},
        json={"query": query},
        timeout=timeout,
    )
    resp.raise_for_status()
    return resp.json()


def _harvest_one_twitch_category(spec: dict[str, Any], clips_per_period: int = 80, streams_limit: int = 60) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    session = requests.Session()
    game = spec["game"]
    brand_keys = tuple(spec["brand_keys"])
    vcls = spec["visual_class"]
    role = spec["role"]
    escaped_game = game.replace("\\", "\\\\").replace('"', '\\"')

    t_out: list[dict[str, Any]] = []
    v_out: list[dict[str, Any]] = []
    seen_slugs: set[str] = set()

    for period in spec.get("periods", ("ALL_TIME",)):
        q = f'''
        {{
          game(name: "{escaped_game}") {{
            displayName
            clips(first: {clips_per_period}, criteria: {{period: {period}}}) {{
              edges {{
                node {{
                  id
                  slug
                  title
                  viewCount
                  thumbnailURL
                  broadcaster {{ login displayName }}
                }}
              }}
            }}
          }}
        }}
        '''
        try:
            data = _twitch_gql_post(session, q)
            gnode = (data.get("data") or {}).get("game") or {}
            edges = ((gnode.get("clips") or {}).get("edges")) or []
        except Exception:
            continue

        for edge in edges:
            node = (edge or {}).get("node") or {}
            slug = str(node.get("slug") or node.get("id") or "").strip()
            if not slug or slug in seen_slugs:
                continue
            seen_slugs.add(slug)
            title = clean_text(str(node.get("title") or ""), 280)
            bc = node.get("broadcaster") or {}
            login = norm_handle(str(bc.get("login") or ""))
            disp = clean_text(str(bc.get("displayName") or login), 80)
            thumb = str(node.get("thumbnailURL") or "").strip()
            if not title or is_off_limits_brand_ref(f"{login} {disp} {title}"):
                continue
            is_ad = bool(_AD_TEXT_REGEX.search(title))
            is_cosplay = bool(_COSPLAY_TEXT_REGEX.search(title)) or (role == "cosplay_or_beauty")
            eff_role = "ad" if is_ad else ("cosplay" if is_cosplay else role)
            eff_vcls = "tiktok_shop_product_ad" if is_ad else ("cosplay_live_action" if is_cosplay else vcls)
            eff_bkeys = () if (is_ad or is_cosplay) else brand_keys

            t_out.append({
                "platform": "tiktok",
                "author": login,
                "display_name": disp,
                "caption": f"{title} #{re.sub(r'[^a-z0-9]+', '', game.lower())}",
                "audio": f"original sound - {login}" if login else "",
                "search_topic": game,
                "ocr_text": "",
                "brand_keys": eff_bkeys,
                "role": eff_role,
                "source": "twitch_gql_clips",
                "clip_id": f"tw_{slug}",
            })
            if thumb.startswith("https://"):
                v_out.append({
                    "image_url": thumb,
                    "local_path": "",
                    "brand_key": eff_bkeys[0] if eff_bkeys else "a3fbbea9",
                    "visual_class": eff_vcls,
                    "niche_label": 1 if eff_bkeys else 0,
                    "is_veto": eff_vcls in {"non_vtuber_anime_art", "cosplay_live_action", "tiktok_shop_product_ad", "off_niche_lifestyle_pets_food", "blank_text_screen_or_ui"},
                    "source": "twitch_gql_clip_thumb",
                    "author": login,
                    "caption_hint": title,
                    "platform": "tiktok",
                    "already_cropped": True,
                })

    # Also grab active live streams (freeformTags + live preview thumbnails!)
    q_streams = f'''
    {{
      game(name: "{escaped_game}") {{
        streams(first: {streams_limit}) {{
          edges {{
            node {{
              id
              title
              viewersCount
              previewImageURL(width: 440, height: 248)
              broadcaster {{ login displayName }}
              freeformTags {{ name }}
            }}
          }}
        }}
      }}
    }}
    '''
    try:
        data = _twitch_gql_post(session, q_streams)
        gnode = (data.get("data") or {}).get("game") or {}
        s_edges = ((gnode.get("streams") or {}).get("edges")) or []
    except Exception:
        s_edges = []

    for edge in s_edges:
        node = (edge or {}).get("node") or {}
        sid = str(node.get("id") or "").strip()
        title = clean_text(str(node.get("title") or ""), 280)
        bc = node.get("broadcaster") or {}
        login = norm_handle(str(bc.get("login") or ""))
        disp = clean_text(str(bc.get("displayName") or login), 80)
        tags = [clean_text(str(t.get("name") or ""), 32) for t in (node.get("freeformTags") or []) if isinstance(t, dict)]
        thumb = str(node.get("previewImageURL") or "").strip()
        if not title or is_off_limits_brand_ref(f"{login} {disp} {title}"):
            continue
        tag_blob = " ".join(f"#{re.sub(r'[^a-zA-Z0-9_]+', '', t)}" for t in tags[:6] if t)
        full_cap = clean_text(f"{title} {tag_blob}", 320)
        low_all = f"{full_cap} {login} {disp}".lower()

        is_ad = bool(_AD_TEXT_REGEX.search(full_cap))
        is_cosplay = bool(_COSPLAY_TEXT_REGEX.search(full_cap)) or (role == "cosplay_or_beauty")
        eff_bkeys = list(brand_keys)
        eff_vcls = vcls
        eff_role = role
        # Tag-based enrichment: VTuber streams playing any game -> vtuber_avatar / a3fbbea9!
        if any(vt in low_all for vt in ("vtuber", "envtuber", "pngtuber", "hololive", "nijisanji")) and not is_cosplay and not is_ad:
            if "a3fbbea9" not in eff_bkeys and "unseen_indie_vtuber_en" not in eff_bkeys:
                eff_bkeys = ["a3fbbea9"]
            eff_vcls = "vtuber_avatar"
            eff_role = "niche"
        elif any(id_t in low_all for id_t in ("indonesia", "indo", "bahasa", "mabar", "idgaming")) and role == "niche":
            eff_bkeys = ["unseen_id_gaming"]
        if is_ad:
            eff_bkeys = []
            eff_role = "ad"
            eff_vcls = "tiktok_shop_product_ad"
        elif is_cosplay:
            eff_bkeys = []
            eff_role = "cosplay"
            eff_vcls = "cosplay_live_action"

        t_out.append({
            "platform": "youtube",
            "author": login,
            "display_name": disp,
            "caption": full_cap,
            "audio": "",
            "search_topic": game,
            "ocr_text": "",
            "brand_keys": tuple(eff_bkeys),
            "role": eff_role,
            "source": "twitch_gql_streams",
            "clip_id": f"tws_{sid or stable_hash_id(login, title, length=10)}",
        })
        if thumb.startswith("https://"):
            v_out.append({
                "image_url": thumb,
                "local_path": "",
                "brand_key": eff_bkeys[0] if eff_bkeys else "a3fbbea9",
                "visual_class": eff_vcls,
                "niche_label": 1 if eff_bkeys else 0,
                "is_veto": eff_vcls in {"non_vtuber_anime_art", "cosplay_live_action", "tiktok_shop_product_ad", "off_niche_lifestyle_pets_food", "blank_text_screen_or_ui"},
                "source": "twitch_gql_stream_thumb",
                "author": login,
                "caption_hint": full_cap,
                "platform": "youtube",
                "already_cropped": True,
            })

    return t_out, v_out


def _harvest_one_twitch_channel(spec: dict[str, Any], clips_limit: int = 80) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    session = requests.Session()
    login = spec["login"]
    brand_keys = tuple(spec["brand_keys"])
    vcls = spec["visual_class"]
    role = spec["role"]
    t_out: list[dict[str, Any]] = []
    v_out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for period in ("ALL_TIME", "LAST_MONTH"):
        q = f'''
        {{
          user(login: "{login}") {{
            displayName
            clips(first: {clips_limit}, criteria: {{period: {period}}}) {{
              edges {{
                node {{
                  id
                  slug
                  title
                  thumbnailURL
                  game {{ displayName }}
                }}
              }}
            }}
          }}
        }}
        '''
        try:
            data = _twitch_gql_post(session, q)
            unode = (data.get("data") or {}).get("user") or {}
            disp = clean_text(str(unode.get("displayName") or login), 80)
            edges = ((unode.get("clips") or {}).get("edges")) or []
        except Exception:
            continue
        for edge in edges:
            node = (edge or {}).get("node") or {}
            slug = str(node.get("slug") or node.get("id") or "").strip()
            if not slug or slug in seen:
                continue
            seen.add(slug)
            title = clean_text(str(node.get("title") or ""), 280)
            gname = clean_text(str(((node.get("game") or {}).get("displayName")) or ""), 60)
            thumb = str(node.get("thumbnailURL") or "").strip()
            if not title or is_off_limits_brand_ref(f"{login} {title}"):
                continue
            t_out.append({
                "platform": "tiktok",
                "author": norm_handle(login),
                "display_name": disp,
                "caption": title,
                "audio": f"original sound - {login}",
                "search_topic": gname,
                "ocr_text": "",
                "brand_keys": brand_keys,
                "role": role,
                "source": "twitch_gql_channel_clips",
                "clip_id": f"twc_{slug}",
            })
            if thumb.startswith("https://"):
                v_out.append({
                    "image_url": thumb,
                    "local_path": "",
                    "brand_key": brand_keys[0],
                    "visual_class": vcls,
                    "niche_label": 1,
                    "is_veto": False,
                    "source": "twitch_gql_channel_thumb",
                    "author": norm_handle(login),
                    "caption_hint": title,
                    "platform": "tiktok",
                    "already_cropped": True,
                })
    return t_out, v_out


def harvest_twitch_public(max_workers: int = 8) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Harvest public Twitch clips + live streams across all niche & veto categories."""
    t_all: list[dict[str, Any]] = []
    v_all: list[dict[str, Any]] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as pool:
        futs = [pool.submit(_harvest_one_twitch_category, spec) for spec in TWITCH_CATEGORY_SPECS]
        futs.extend(pool.submit(_harvest_one_twitch_channel, spec) for spec in TWITCH_CHANNEL_SPECS)
        for fut in concurrent.futures.as_completed(futs):
            try:
                t_part, v_part = fut.result()
                t_all.extend(t_part)
                v_all.extend(v_part)
            except Exception:
                continue
    return t_all, v_all


def _harvest_one_youtube_rss(spec: dict[str, Any]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    url = f"https://www.youtube.com/feeds/videos.xml?channel_id={spec['channel_id']}"
    t_out: list[dict[str, Any]] = []
    v_out: list[dict[str, Any]] = []
    try:
        resp = requests.get(url, headers={"User-Agent": USER_AGENT}, timeout=10)
        if resp.status_code != 200 or not resp.text:
            return t_out, v_out
        root = ET.fromstring(resp.text)
    except Exception:
        return t_out, v_out

    ns = {
        "atom": "http://www.w3.org/2005/Atom",
        "yt": "http://www.youtube.com/xml/schemas/2015",
        "media": "http://search.yahoo.com/mrss/",
    }
    ch_title_el = root.find("atom:title", ns)
    ch_title = clean_text(ch_title_el.text if ch_title_el is not None else spec["label"], 80)
    author_handle = norm_handle(spec["label"])

    for entry in root.findall("atom:entry", ns):
        vid_el = entry.find("yt:videoId", ns)
        title_el = entry.find("atom:title", ns)
        vid = (vid_el.text or "").strip() if vid_el is not None else ""
        title = clean_text(title_el.text if title_el is not None else "", 280)
        if not title or is_off_limits_brand_ref(f"{ch_title} {title}"):
            continue
        thumb_el = entry.find("media:group/media:thumbnail", ns)
        thumb = thumb_el.attrib.get("url", "") if thumb_el is not None else (
            f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg" if vid else ""
        )
        desc_el = entry.find("media:group/media:description", ns)
        desc_snippet = clean_text(desc_el.text if desc_el is not None else "", 140)
        caption = clean_text(f"{title} {desc_snippet[:90]}", 300) if desc_snippet else title

        is_ad = bool(_AD_TEXT_REGEX.search(caption))
        bkeys = () if is_ad else tuple(spec["brand_keys"])
        role = "ad" if is_ad else spec["role"]
        vcls = "tiktok_shop_product_ad" if is_ad else spec["visual_class"]

        t_out.append({
            "platform": "youtube",
            "author": author_handle,
            "display_name": ch_title,
            "caption": caption,
            "audio": "",
            "search_topic": ch_title,
            "ocr_text": "",
            "brand_keys": bkeys,
            "role": role,
            "source": "youtube_rss",
            "clip_id": f"yt_{vid or stable_hash_id(author_handle, title, length=10)}",
        })
        if thumb.startswith("https://"):
            v_out.append({
                "image_url": thumb,
                "local_path": "",
                "brand_key": bkeys[0] if bkeys else "a3fbbea9",
                "visual_class": vcls,
                "niche_label": 1 if bkeys else 0,
                "is_veto": vcls in {"non_vtuber_anime_art", "cosplay_live_action", "tiktok_shop_product_ad", "off_niche_lifestyle_pets_food", "blank_text_screen_or_ui"},
                "source": "youtube_rss_thumb",
                "author": author_handle,
                "caption_hint": title,
                "platform": "youtube",
                "already_cropped": True,
            })
    return t_out, v_out


def harvest_youtube_rss_public(max_workers: int = 8) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    t_all: list[dict[str, Any]] = []
    v_all: list[dict[str, Any]] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as pool:
        futs = [pool.submit(_harvest_one_youtube_rss, spec) for spec in YOUTUBE_RSS_SPECS]
        for fut in concurrent.futures.as_completed(futs):
            try:
                tp, vp = fut.result()
                t_all.extend(tp)
                v_all.extend(vp)
            except Exception:
                continue
    return t_all, v_all


def harvest_hf_public_rows(max_ag_news: int = 1200, max_spam: int = 800) -> list[dict[str, Any]]:
    """Fetch real public text rows from HuggingFace Datasets Server for off-niche & spam/ad negatives."""
    out: list[dict[str, Any]] = []
    session = requests.Session()
    headers = {"User-Agent": USER_AGENT}

    # 1. fancyzhx/ag_news (World=0, Sports=1, Business=2, Sci/Tech=3) -> Sports maps to G2G/sports or off-niche; World/Business/SciTech are clean off-niche!
    for offset in range(0, max_ag_news, 100):
        url = f"https://datasets-server.huggingface.co/rows?dataset=fancyzhx/ag_news&config=default&split=train&offset={offset}&length=100"
        try:
            r = session.get(url, headers=headers, timeout=10)
            if r.status_code != 200:
                break
            rows = r.json().get("rows") or []
        except Exception:
            break
        if not rows:
            break
        for item in rows:
            row = item.get("row") or {}
            txt = clean_text(str(row.get("text") or ""), 240)
            lbl = int(row.get("label", 0))
            if not txt:
                continue
            low = txt.lower()
            is_g2g_sport = lbl == 1 and any(w in low for w in ("nba", "nfl", "basketball", "football", "boxing", "lebron", "playoff"))
            out.append({
                "platform": "instagram",
                "author": f"news_desk_{offset}_{item.get('row_idx', 0)}",
                "display_name": "Daily News Feed",
                "caption": txt,
                "audio": "",
                "search_topic": "",
                "ocr_text": "",
                "brand_keys": ("f3a1aa5a",) if is_g2g_sport else (),
                "role": "niche" if is_g2g_sport else "off_niche",
                "source": "hf_ag_news",
                "clip_id": f"hf_ag_{item.get('row_idx', offset)}",
            })

    # 2. ucirvine/sms_spam (label 1 = spam/promo/ad, label 0 = casual off-niche)
    for offset in range(0, max_spam, 100):
        url = f"https://datasets-server.huggingface.co/rows?dataset=ucirvine/sms_spam&config=plain_text&split=train&offset={offset}&length=100"
        try:
            r = session.get(url, headers=headers, timeout=10)
            if r.status_code != 200:
                break
            rows = r.json().get("rows") or []
        except Exception:
            break
        if not rows:
            break
        for item in rows:
            row = item.get("row") or {}
            txt = clean_text(str(row.get("sms") or row.get("text") or ""), 240)
            lbl = int(row.get("label", 0))
            if not txt:
                continue
            is_spam = lbl == 1
            out.append({
                "platform": "tiktok",
                "author": f"promo_acct_{item.get('row_idx', offset)}" if is_spam else f"daily_user_{item.get('row_idx', offset)}",
                "display_name": "",
                "caption": txt,
                "audio": "Promoted Sound" if is_spam else "",
                "search_topic": "",
                "ocr_text": "",
                "brand_keys": (),
                "role": "ad" if is_spam else "off_niche",
                "source": "hf_sms_spam",
                "clip_id": f"hf_sms_{item.get('row_idx', offset)}",
            })

    return out


# ---------------------------------------------------------------------------
# Pair generation (standard positives, caption-sparse positives, cross-brand
# hard negatives, off-niche/cosplay/TikTok Shop ad vetoes)
# ---------------------------------------------------------------------------

def _make_sparse_caption(caption: str, brand_key: str) -> str:
    """Create a realistic caption-sparse version by removing explicit brand/game keywords and hashtags."""
    pat = _EXPLICIT_STRIP_PATTERNS.get(brand_key)
    stripped = re.sub(r"#[A-Za-z0-9_\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af]+", "", caption or "")
    if pat is not None:
        stripped = pat.sub("", stripped)
    stripped = clean_text(stripped, 220)
    if len(stripped) < 4:
        return "no way that just happened"
    return stripped


def _expand_ad_templates(rng: random.Random, count: int = 400) -> list[dict[str, Any]]:
    """Generate diverse TikTok Shop / sponsored ad variations with unique creator group IDs."""
    products = (
        "RGB gaming chair", "magnetic phone cooler", "wireless gaming earbuds", "hall-effect keyboard",
        "holo chrome nail gel kit", "anime cosplay wig", "NBA retro jersey", "vitamin C glow serum",
        "portable travel neck pillow", "energy hydration powder", "LED desk light strip", "mini tripod ring light",
        "wireless mouse pad", "cat paw keycaps", "protein shaker bottle", "ergonomic wrist rest",
    )
    ctas = (
        "Tap the yellow basket before it sells out!",
        "Checkout keranjang kuning sekarang gratis ongkir!",
        "Link in yellow cart 60% off flash sale today only!",
        "Sponsored - Shop Now with code SAVE30 at checkout!",
        "Paid partnership: grab yours from TikTok Shop below!",
        "Install now and claim your free starter voucher!",
    )
    hooks = (
        "Stop scrolling!", "TikTok made me buy this", "Restock alert!", "Huge flash deal",
        "Promo murah meriah!", "Best budget upgrade for gamers", "Why is nobody talking about this deal",
    )
    tags_pool = (
        "#tiktokshop #fyp #deal #sponsored",
        "#tiktokmademebuyit #shopnow #ad",
        "#keranjangkuning #promo #diskon #tiktokshop",
        "#paidpartnership #affiliate #flashsale",
        "#gaming #setup #tiktokshop #ad",
        "#vtuber #merch #shopnow #sponsored",
    )
    out: list[dict[str, Any]] = []
    for idx in range(count):
        prod = rng.choice(products)
        cta = rng.choice(ctas)
        hook = rng.choice(hooks)
        tags = rng.choice(tags_pool)
        plat = rng.choice(("tiktok", "instagram", "youtube"))
        author = f"shoppromo_{idx:04d}"
        cap = f"{hook} {prod} — {cta} {tags}"
        out.append({
            "platform": plat,
            "author": author,
            "display_name": f"Shop Deals {idx}",
            "caption": cap,
            "audio": rng.choice(("Promoted Music", "Sponsored Audio", f"original sound - {author}")),
            "search_topic": "TikTok Shop",
            "ocr_text": rng.choice(("SHOP NOW 50% OFF", "YELLOW BASKET", "SPONSORED", "")),
            "brand_keys": (),
            "role": "ad",
            "source": "curated_tiktok_shop_ads",
            "clip_id": f"ad_tpl_{idx:04d}",
        })
    return out


def _expand_cosplay_and_trap_negatives(rng: random.Random, count: int = 180) -> list[dict[str, Any]]:
    """Generate diverse cosplay & homonym trap negatives with unique creator group IDs."""
    chars = (
        "Gawr Gura", "Houshou Marine", "Usada Pekora", "Sakura Miko", "Mori Calliope",
        "Hoshimachi Suisei", "Shirakami Fubuki", "Kobo Kanaeru", "Ironmouse", "Hu Tao",
        "Raiden Shogun", "Hatsune Miku", "Rem", "Asuna", "Nezuko",
    )
    events = ("Anime Expo", "Comic Con", "Comiket", "Cosplay Matsuri", "AFA Singapore", "Cosplay Contest")
    actions = (
        "cosplay wig styling tutorial",
        "cosplay makeup transformation IRL",
        "trying on cosplay costume at",
        "costest photoshoot backstage at",
        "handcrafted EVA foam prop build for",
    )
    out: list[dict[str, Any]] = []
    for idx in range(count):
        ch = rng.choice(chars)
        ev = rng.choice(events)
        act = rng.choice(actions)
        author = f"cosplayer_{idx:04d}"
        cap = f"{ch} {act} {ev}! #cosplay #cosplayer #irlcosplay #costest"
        out.append({
            "platform": rng.choice(("tiktok", "instagram", "youtube")),
            "author": author,
            "display_name": f"Cosplay Studio {idx}",
            "caption": cap,
            "audio": f"original sound - {author}",
            "search_topic": "Cosplay",
            "ocr_text": rng.choice(("COSPLAY IRL", "WIG TUTORIAL", "COSTEST", "")),
            "brand_keys": (),
            "role": "cosplay",
            "source": "curated_cosplay_traps",
            "clip_id": f"cos_tpl_{idx:04d}",
        })
    return out


def build_text_and_vision_datasets(
    raw_text_items: Sequence[Mapping[str, Any]],
    raw_vision_items: Sequence[Mapping[str, Any]],
    profiles: Mapping[str, BrandProfile],
    *,
    seed: int = 20261217,
    target_min_text_pairs: int = 26000,
    target_min_vision_samples: int = 10000,
) -> tuple[dict[str, list[dict[str, Any]]], dict[str, list[dict[str, Any]]], dict[str, Any]]:
    """Construct zero-leakage grouped train/val/frozen_test splits for M1a (text) and M1b (vision)."""
    rng = random.Random(seed)
    known_brand_keys = sorted(k for k, p in profiles.items() if not p.unseen_holdout_brand)
    unseen_brand_keys = sorted(k for k, p in profiles.items() if p.unseen_holdout_brand)
    all_brand_keys = known_brand_keys + unseen_brand_keys

    # Pre-assign every raw item to a split strictly by its canonical group_id & unseen-brand status
    # so NO creator/clip/caption ever crosses splits!
    text_splits: dict[str, list[dict[str, Any]]] = {"train": [], "val": [], "frozen_test": []}
    seen_pair_ids: set[str] = set()

    def _emit_pair(
        *,
        split: str,
        group_id: str,
        brand_key: str,
        item: Mapping[str, Any],
        niche_label: int,
        ad_label: int,
        quality_label: int,
        bucket: str,
        caption_override: str | None = None,
        author_override: str | None = None,
        is_sparse: bool = False,
    ) -> None:
        prof = profiles[brand_key]
        cap = clean_text(caption_override if caption_override is not None else str(item.get("caption") or ""), 320)
        author = norm_handle(author_override if author_override is not None else str(item.get("author") or ""))
        disp = clean_text(str(item.get("display_name") or ""), 80) if author_override is None else ""
        audio = clean_text(str(item.get("audio") or ""), 100)
        topic = clean_text(str(item.get("search_topic") or ""), 80) if not is_sparse else ""
        ocr = clean_text(str(item.get("ocr_text") or ""), 180)
        plat = str(item.get("platform") or "tiktok").lower()

        brand_summary = prof.summary_text()
        item_text = format_feed_item_text(
            platform=plat,
            author=author,
            display_name=disp,
            caption=cap,
            hashtags=extract_hashtags(cap),
            audio=audio,
            search_topic=topic,
            ocr_text=ocr,
        )
        sid = stable_hash_id(split, brand_key, group_id, bucket, cap[:120], author, length=16)
        if sid in seen_pair_ids:
            return
        seen_pair_ids.add(sid)

        sample = TextSample(
            sample_id=sid,
            group_id=group_id,
            brand_key=brand_key,
            brand_summary=brand_summary,
            item_text=item_text,
            platform=plat,
            author=author,
            display_name=disp,
            caption=cap,
            audio=audio,
            ocr_text=ocr,
            niche_label=int(niche_label),
            ad_sponsor_label=int(ad_label),
            quality_label=int(quality_label),
            bucket=bucket,
            source=str(item.get("source") or "unknown"),
            is_caption_sparse=bool(is_sparse),
            is_unseen_brand=bool(prof.unseen_holdout_brand),
            extra_keywords=prof.keywords[:15],
        )
        text_splits[split].append(sample.to_dict())

    # Inject curated hard negatives + expanded TikTok Shop ad corpus into raw items
    enriched_raw: list[dict[str, Any]] = [dict(x) for x in raw_text_items]
    for idx, hn in enumerate(CURATED_HARD_NEGATIVES):
        enriched_raw.append({
            "platform": ("tiktok", "instagram", "youtube")[idx % 3],
            "author": hn["author"],
            "display_name": hn["author"],
            "caption": hn["caption"],
            "audio": hn["audio"],
            "search_topic": "",
            "ocr_text": "",
            "brand_keys": (),
            "role": "ad" if hn["ad"] else ("cosplay" if hn["bucket"] == "negative_cosplay" else "off_niche"),
            "source": "curated_hard_negatives",
            "clip_id": f"chn_{idx:03d}",
        })
    enriched_raw.extend(_expand_ad_templates(rng, count=480))
    enriched_raw.extend(_expand_cosplay_and_trap_negatives(rng, count=180))

    # Build deterministic split mapping per group_id AND per normalized caption
    # so identical captions from different crawls never cross splits!
    caption_to_split: dict[str, str] = {}
    creator_to_split: dict[str, str] = {}

    for item in enriched_raw:
        item_bkeys = tuple(b for b in (item.get("brand_keys") or ()) if b in profiles)
        is_unseen_item = any(profiles[b].unseen_holdout_brand for b in item_bkeys)
        author = norm_handle(str(item.get("author") or ""))
        cap_norm = clean_text(str(item.get("caption") or ""), 200).lower()
        gid = make_group_id(
            author=author,
            clip_id=str(item.get("clip_id") or ""),
            caption=cap_norm,
            fallback=f"{item.get('source', '')}:{cap_norm[:40]}",
        )

        # Resolve split consistently by unseen-brand -> creator -> caption -> group hash
        if is_unseen_item:
            split = "frozen_test"
        elif author and author in creator_to_split:
            split = creator_to_split[author]
        elif len(cap_norm) >= 24 and cap_norm in caption_to_split:
            split = caption_to_split[cap_norm]
        else:
            split = assign_group_split(gid, is_unseen_brand=False, seed=seed, val_ratio=0.12, test_ratio=0.14)

        if author and author not in ("unknown", "anon"):
            creator_to_split[author] = split
        if len(cap_norm) >= 24:
            caption_to_split[cap_norm] = split

        role = str(item.get("role") or "off_niche")
        is_ad = 1 if (role == "ad" or _AD_TEXT_REGEX.search(cap_norm)) else 0
        is_cosplay = role in ("cosplay", "cosplay_or_beauty") or bool(_COSPLAY_TEXT_REGEX.search(cap_norm))
        quality = 0 if (is_ad or len(cap_norm) < 4 or "loading" in cap_norm[:16]) else 1

        # Pool of brands legal for this split (unseen brands ONLY allowed in frozen_test!)
        eligible_brands = all_brand_keys if split == "frozen_test" else known_brand_keys

        if item_bkeys and not is_ad and not is_cosplay:
            # 1. Positive pair(s) for item's matching brand(s)
            for bkey in item_bkeys:
                if bkey not in eligible_brands:
                    continue
                _emit_pair(
                    split=split,
                    group_id=gid,
                    brand_key=bkey,
                    item=item,
                    niche_label=1,
                    ad_label=0,
                    quality_label=quality,
                    bucket="positive_standard",
                    is_sparse=False,
                )
                # 2. Caption-sparse positive variant (teaches & tests sparse-caption generalization!)
                sparse_cap = _make_sparse_caption(str(item.get("caption") or ""), bkey)
                if sparse_cap != clean_text(str(item.get("caption") or ""), 320):
                    # Also keep creator handle OR subtle audio/context so model uses full signals
                    _emit_pair(
                        split=split,
                        group_id=gid,
                        brand_key=bkey,
                        item=item,
                        niche_label=1,
                        ad_label=0,
                        quality_label=quality,
                        bucket="positive_sparse",
                        caption_override=sparse_cap,
                        is_sparse=True,
                    )

            # 3. Cross-brand hard negatives (pair real item with 2 unrelated brands!)
            other_brands = [b for b in eligible_brands if b not in item_bkeys]
            if other_brands:
                # For gaming items, prefer non-gaming brands (vtubers, g2g) + unrelated gaming genres
                k_neg = min(2, len(other_brands))
                for neg_b in rng.sample(other_brands, k=k_neg):
                    # Avoid false negative between Timmy and FPS Esports (they overlap!)
                    if set(item_bkeys) & {"42637bcb", "fps_esports"} and neg_b in {"42637bcb", "fps_esports"}:
                        continue
                    if set(item_bkeys) & {"a3fbbea9", "unseen_indie_vtuber_en"} and neg_b in {"a3fbbea9", "unseen_indie_vtuber_en"}:
                        continue
                    _emit_pair(
                        split=split,
                        group_id=gid,
                        brand_key=neg_b,
                        item=item,
                        niche_label=0,
                        ad_label=0,
                        quality_label=quality,
                        bucket="negative_cross_brand",
                        is_sparse=False,
                    )
        else:
            # Off-niche, cosplay, non-VTuber anime, or TikTok Shop ad -> pair against 2-3 target brands as hard negative!
            bucket = (
                "negative_ad" if is_ad else (
                    "negative_cosplay" if is_cosplay else "negative_off_niche"
                )
            )
            k_pair = 3 if (is_ad or is_cosplay or role == "non_vtuber_anime") else 2
            chosen = rng.sample(eligible_brands, k=min(k_pair, len(eligible_brands)))
            if role == "non_vtuber_anime" and "a3fbbea9" in eligible_brands and "a3fbbea9" not in chosen:
                chosen[0] = "a3fbbea9"
            for bkey in chosen:
                _emit_pair(
                    split=split,
                    group_id=gid,
                    brand_key=bkey,
                    item=item,
                    niche_label=0,
                    ad_label=is_ad,
                    quality_label=quality,
                    bucket=bucket,
                    is_sparse=False,
                )

    # If raw public + local count is below target_min_text_pairs (e.g., offline mode or fewer API rows),
    # expand additional cross-brand negative pairs strictly WITHIN each existing split (zero cross-split leakage!).
    total_text = sum(len(v) for v in text_splits.values())
    if total_text < target_min_text_pairs:
        for split_name in ("train", "val", "frozen_test"):
            eligible_brands = all_brand_keys if split_name == "frozen_test" else known_brand_keys
            snapshot = list(text_splits[split_name])
            for row in snapshot:
                if sum(len(v) for v in text_splits.values()) >= target_min_text_pairs:
                    break
                if row["bucket"] not in ("positive_standard", "negative_off_niche", "negative_ad"):
                    continue
                alt_brands = [b for b in eligible_brands if b != row["brand_key"]]
                if not alt_brands:
                    continue
                neg_b = rng.choice(alt_brands)
                if row["brand_key"] in {"42637bcb", "fps_esports"} and neg_b in {"42637bcb", "fps_esports"}:
                    continue
                if row["brand_key"] in {"a3fbbea9", "unseen_indie_vtuber_en"} and neg_b in {"a3fbbea9", "unseen_indie_vtuber_en"}:
                    continue
                _emit_pair(
                    split=split_name,
                    group_id=row["group_id"],
                    brand_key=neg_b,
                    item=row,
                    niche_label=0,
                    ad_label=int(row["ad_sponsor_label"]),
                    quality_label=int(row["quality_label"]),
                    bucket="negative_cross_brand" if row["niche_label"] == 1 else row["bucket"],
                    is_sparse=False,
                )

    # --- Vision Dataset Split (same creator->split map so text & vision never leak across splits!) ---
    vision_splits: dict[str, list[dict[str, Any]]] = {"train": [], "val": [], "frozen_test": []}
    seen_vis_ids: set[str] = set()

    for vitem in raw_vision_items:
        vcls = str(vitem.get("visual_class") or "off_niche_lifestyle_pets_food")
        vid = validate_visual_class(vcls)
        bkey = str(vitem.get("brand_key") or "a3fbbea9")
        if bkey not in profiles:
            bkey = "a3fbbea9"
        prof = profiles[bkey]
        author = norm_handle(str(vitem.get("author") or ""))
        cap_hint = clean_text(str(vitem.get("caption_hint") or ""), 160)
        img_url = str(vitem.get("image_url") or "").strip()
        local_p = str(vitem.get("local_path") or "").strip()
        if not img_url and not local_p:
            continue

        gid = make_group_id(author=author, clip_id=stable_hash_id(img_url or local_p, length=12), caption=cap_hint)
        # Local phone shots / VOD frames go into frozen_test (offline eval ONLY; never bundled into Colab zip!)
        if local_p and not img_url:
            split = "frozen_test"
        elif prof.unseen_holdout_brand:
            split = "frozen_test"
        elif author and author in creator_to_split:
            split = creator_to_split[author]
        else:
            split = assign_group_split(gid, is_unseen_brand=False, seed=seed, val_ratio=0.12, test_ratio=0.14)
        if author and author not in ("unknown", "anon") and not (local_p and not img_url):
            creator_to_split.setdefault(author, split)

        sid = stable_hash_id("vis", split, img_url or local_p, vcls, bkey, length=16)
        if sid in seen_vis_ids:
            continue
        seen_vis_ids.add(sid)

        vs = VisionSample(
            sample_id=sid,
            group_id=gid,
            brand_key=bkey,
            visual_class=vcls,
            visual_class_id=vid,
            niche_label=int(vitem.get("niche_label", 0)),
            is_veto=bool(vitem.get("is_veto", False)),
            source=str(vitem.get("source") or "unknown"),
            image_url=img_url,
            local_path=local_p,
            caption_hint=cap_hint,
            author=author,
            platform=str(vitem.get("platform") or "tiktok"),
            is_unseen_brand=bool(prof.unseen_holdout_brand),
            already_cropped=bool(vitem.get("already_cropped", True)),
        )
        vision_splits[split].append(vs.to_dict())

    # Enforce strict zero-leakage post-filter (guaranteed 0 overlap across group_id, creator, caption)
    text_splits = _enforce_strict_zero_leakage(text_splits)
    vision_splits = _enforce_strict_zero_leakage(vision_splits)

    text_audit = audit_zero_leakage(text_splits["train"], text_splits["val"], text_splits["frozen_test"])
    vision_audit = audit_zero_leakage(vision_splits["train"], vision_splits["val"], vision_splits["frozen_test"])
    assert text_audit["passed"], f"Text zero-leakage audit FAILED: {text_audit}"
    assert vision_audit["passed"], f"Vision zero-leakage audit FAILED: {vision_audit}"

    stats = {
        "generated_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "seed": seed,
        "text_counts": {k: len(v) for k, v in text_splits.items()},
        "text_total": sum(len(v) for v in text_splits.values()),
        "vision_counts": {k: len(v) for k, v in vision_splits.items()},
        "vision_total": sum(len(v) for v in vision_splits.values()),
        "text_by_source": dict(Counter(r["source"] for rows in text_splits.values() for r in rows)),
        "text_by_bucket": dict(Counter(r["bucket"] for rows in text_splits.values() for r in rows)),
        "text_by_brand": dict(Counter(r["brand_key"] for rows in text_splits.values() for r in rows)),
        "vision_by_class": dict(Counter(r["visual_class"] for rows in vision_splits.values() for r in rows)),
        "vision_by_source": dict(Counter(r["source"] for rows in vision_splits.values() for r in rows)),
        "text_leakage_audit": text_audit,
        "vision_leakage_audit": vision_audit,
        "colab_vision_download_ready": sum(1 for r in vision_splits["train"] + vision_splits["val"] if r.get("image_url")),
        "target_min_text_pairs": target_min_text_pairs,
        "target_min_vision_samples": target_min_vision_samples,
    }
    return text_splits, vision_splits, stats


def _enforce_strict_zero_leakage(splits: dict[str, list[dict[str, Any]]]) -> dict[str, list[dict[str, Any]]]:
    """Drop any train/val row that collides with frozen_test on group_id, creator, or long caption, and drop val rows colliding with train."""
    test_rows = splits["frozen_test"]
    test_groups = {str(r.get("group_id") or "") for r in test_rows if r.get("group_id")}
    test_creators = {
        norm_handle(str(r.get("author") or ""))
        for r in test_rows
        if norm_handle(str(r.get("author") or "")) not in ("", "unknown", "anon")
    }
    test_caps = {
        clean_text(str(r.get("caption") or ""), 200).lower()
        for r in test_rows
        if len(clean_text(str(r.get("caption") or ""), 200)) >= 24
    }
    test_unseen_brands = {str(r.get("brand_key")) for r in test_rows if r.get("is_unseen_brand")}

    def _clean_against(rows: list[dict[str, Any]], bad_g: set[str], bad_c: set[str], bad_cap: set[str], bad_brands: set[str]) -> list[dict[str, Any]]:
        kept: list[dict[str, Any]] = []
        for r in rows:
            if r.get("is_unseen_brand") or str(r.get("brand_key")) in bad_brands:
                continue
            if str(r.get("group_id") or "") in bad_g:
                continue
            cr = norm_handle(str(r.get("author") or ""))
            if cr and cr in bad_c:
                continue
            cp = clean_text(str(r.get("caption") or ""), 200).lower()
            if len(cp) >= 24 and cp in bad_cap:
                continue
            kept.append(r)
        return kept

    clean_train = _clean_against(splits["train"], test_groups, test_creators, test_caps, test_unseen_brands)
    train_groups = {str(r.get("group_id") or "") for r in clean_train if r.get("group_id")}
    train_creators = {
        norm_handle(str(r.get("author") or ""))
        for r in clean_train
        if norm_handle(str(r.get("author") or "")) not in ("", "unknown", "anon")
    }
    clean_val = _clean_against(
        splits["val"],
        test_groups | train_groups,
        test_creators | train_creators,
        test_caps,
        test_unseen_brands,
    )
    return {"train": clean_train, "val": clean_val, "frozen_test": test_rows}


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while chunk := fh.read(65536):
            h.update(chunk)
    return h.hexdigest()


def write_harvest_outputs(
    output_dir: Path,
    text_splits: Mapping[str, Sequence[Mapping[str, Any]]],
    vision_splits: Mapping[str, Sequence[Mapping[str, Any]]],
    stats: Mapping[str, Any],
) -> dict[str, Path]:
    """Write train/val JSONLs, frozen_test/ JSONLs, and SHA-256 dataset manifests."""
    output_dir.mkdir(parents=True, exist_ok=True)
    frozen_dir = output_dir / FROZEN_TEST_SUBDIR
    frozen_dir.mkdir(parents=True, exist_ok=True)

    paths = {
        "train_text": output_dir / "train_text.jsonl",
        "val_text": output_dir / "val_text.jsonl",
        "train_vision": output_dir / "train_vision.jsonl",
        "val_vision": output_dir / "val_vision.jsonl",
        "frozen_test_text": frozen_dir / "frozen_test_text.jsonl",
        "frozen_test_vision": frozen_dir / "frozen_test_vision.jsonl",
        "harvest_stats": output_dir / "harvest_stats.json",
        "dataset_manifest": output_dir / "dataset_manifest.json",
        "frozen_manifest": frozen_dir / "frozen_manifest.json",
    }

    write_jsonl(paths["train_text"], text_splits["train"])
    write_jsonl(paths["val_text"], text_splits["val"])
    write_jsonl(paths["train_vision"], vision_splits["train"])
    write_jsonl(paths["val_vision"], vision_splits["val"])
    write_jsonl(paths["frozen_test_text"], text_splits["frozen_test"])
    write_jsonl(paths["frozen_test_vision"], vision_splits["frozen_test"])
    paths["harvest_stats"].write_text(json.dumps(stats, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    # Manifest for train/val ONLY (safe to bundle for Colab; NEVER lists frozen_test!)
    train_val_files = [paths["train_text"], paths["val_text"], paths["train_vision"], paths["val_vision"], paths["harvest_stats"]]
    brand_holdout_p = output_dir / "val_brand_holdout_text.jsonl"
    if brand_holdout_p.is_file():
        train_val_files.append(brand_holdout_p)
    ds_manifest = {
        "schema_version": 1,
        "generated_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "specialist": "m1_niche",
        "file_count": len(train_val_files),
        "total_bytes": sum(p.stat().st_size for p in train_val_files),
        "metadata": {
            "text_train": len(text_splits["train"]),
            "text_val": len(text_splits["val"]),
            "text_val_brand_holdout": len(text_splits.get("val_brand_holdout", ())),
            "vision_train": len(vision_splits["train"]),
            "vision_val": len(vision_splits["val"]),
            "frozen_test_excluded": True,
        },
        "files": [
            {"path": p.relative_to(output_dir).as_posix(), "size_bytes": int(p.stat().st_size), "sha256": _sha256_file(p)}
            for p in sorted(train_val_files)
        ],
    }
    paths["dataset_manifest"].write_text(json.dumps(ds_manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    # Separate frozen holdout manifest (stays local ONLY, strictly excluded by package_bundle.py)
    frozen_files = [paths["frozen_test_text"], paths["frozen_test_vision"]]
    fr_manifest = {
        "schema_version": 1,
        "generated_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "specialist": "m1_niche_frozen_holdout",
        "file_count": len(frozen_files),
        "total_bytes": sum(p.stat().st_size for p in frozen_files),
        "metadata": {
            "text_frozen_test": len(text_splits["frozen_test"]),
            "vision_frozen_test": len(vision_splits["frozen_test"]),
            "zero_leakage_verified": True,
        },
        "files": [
            {"path": p.relative_to(frozen_dir).as_posix(), "size_bytes": int(p.stat().st_size), "sha256": _sha256_file(p)}
            for p in sorted(frozen_files)
        ],
    }
    paths["frozen_manifest"].write_text(json.dumps(fr_manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return paths


def run_harvest(
    *,
    robotapp_data_dir: Path = DEFAULT_ROBOTAPP_DATA_DIR,
    clipmaker_data_dir: Path = DEFAULT_CLIPMAKER_DATA_DIR,
    output_dir: Path = DEFAULT_OUTPUT_DIR,
    offline: bool = False,
    seed: int = 20261217,
    target_min_text_pairs: int = 26000,
) -> tuple[dict[str, Any], dict[str, Path]]:
    t0 = time.monotonic()
    profiles = load_brand_profiles()
    raw_text: list[dict[str, Any]] = []
    raw_vision: list[dict[str, Any]] = []

    print(f"[Harvest] Loaded {len(profiles)} brand profiles ({sum(1 for p in profiles.values() if p.unseen_holdout_brand)} unseen holdout brands).")

    loc_t, loc_v = harvest_local_robotapp(robotapp_data_dir)
    raw_text.extend(loc_t)
    raw_vision.extend(loc_v)
    print(f"[Harvest] Local RobotApp: text={len(loc_t)}, vision={len(loc_v)}")

    cm_t, cm_v = harvest_local_clipmaker(clipmaker_data_dir)
    raw_text.extend(cm_t)
    raw_vision.extend(cm_v)
    print(f"[Harvest] Local ClipMaker (read-only warmup.db + VODs): text={len(cm_t)}, vision={len(cm_v)}")

    if not offline:
        tw_t, tw_v = harvest_twitch_public(max_workers=8)
        raw_text.extend(tw_t)
        raw_vision.extend(tw_v)
        print(f"[Harvest] Public Twitch GQL: text={len(tw_t)}, vision={len(tw_v)}")

        yt_t, yt_v = harvest_youtube_rss_public(max_workers=8)
        raw_text.extend(yt_t)
        raw_vision.extend(yt_v)
        print(f"[Harvest] Public YouTube RSS: text={len(yt_t)}, vision={len(yt_v)}")

        hf_t = harvest_hf_public_rows()
        raw_text.extend(hf_t)
        print(f"[Harvest] Public HuggingFace Datasets Server: text={len(hf_t)}")

    text_splits, vision_splits, stats = build_text_and_vision_datasets(
        raw_text,
        raw_vision,
        profiles,
        seed=seed,
        target_min_text_pairs=target_min_text_pairs,
    )
    stats["elapsed_s"] = round(time.monotonic() - t0, 2)
    paths = write_harvest_outputs(output_dir, text_splits, vision_splits, stats)
    print(
        f"[Harvest Done] text_total={stats['text_total']} {stats['text_counts']} | "
        f"vision_total={stats['vision_total']} {stats['vision_counts']} | "
        f"zero_leakage=PASS | elapsed={stats['elapsed_s']}s"
    )
    return stats, paths


# ---------------------------------------------------------------------------
# Round-2 Train/Val Enhancement (Frozen Holdout Locked Verbatim, Zero Leakage)
# ---------------------------------------------------------------------------

R2_SUB_BRAND_PROFILES: tuple[tuple[BrandProfile, re.Pattern[str]], ...] = (
    (
        BrandProfile(
            brand_key="sub_valorant",
            brand_id="sub_valorant",
            name="Valorant Clutch Clips",
            topic="Valorant Ranked & Esports Highlights",
            gaming=True,
            keywords=("valorant", "vct", "radiant", "immortal", "jett", "reyna", "ace", "clutch", "1v4", "1v5", "headshot", "spike"),
            creators=("TenZ", "Tarik", "Subroza", "Aspas"),
            search_queries=("valorant ace clutch", "valorant radiant highlights"),
        ),
        re.compile(r"\b(?:valorant|vct|radiant|spike|jett|reyna)\b", re.I),
    ),
    (
        BrandProfile(
            brand_key="sub_r6_siege",
            brand_id="sub_r6_siege",
            name="Rainbow Six Siege Clips",
            topic="Rainbow Six Siege Ranked & Funny Moments",
            gaming=True,
            keywords=("rainbow six", "r6 siege", "r6s", "siege", "jynxzi", "beaulo", "spawnpeek", "1v5", "clutch", "ranked", "operator"),
            creators=("Jynxzi", "Beaulo", "Spoit", "Marley"),
            search_queries=("r6 siege clutch", "rainbow six funny moments"),
        ),
        re.compile(r"\b(?:rainbow\s+six|r6\s*siege|r6s|jynxzi|spawnpeek)\b", re.I),
    ),
    (
        BrandProfile(
            brand_key="sub_tarkov_extraction",
            brand_id="sub_tarkov_extraction",
            name="Extraction Shooter Raids",
            topic="Escape from Tarkov & ARC Raiders Extraction FPS",
            gaming=True,
            keywords=("escape from tarkov", "tarkov", "eft", "arc raiders", "extraction", "raid", "scav", "pmc", "wipe", "loot", "pistol only"),
            creators=("SkiiMaskTimmy", "LVNDMARK", "Pestily", "WillerZ"),
            search_queries=("tarkov raid clutch", "arc raiders extraction clips"),
        ),
        re.compile(r"\b(?:tarkov|arc\s+raiders|extraction|scav|pmc|skiimasktimmy)\b", re.I),
    ),
    (
        BrandProfile(
            brand_key="sub_apex_cs2_fps",
            brand_id="sub_apex_cs2_fps",
            name="CS2 Apex & Warzone FPS",
            topic="Counter-Strike 2, Apex Legends & Call of Duty Warzone",
            gaming=True,
            keywords=("cs2", "csgo", "counter-strike", "apex legends", "warzone", "call of duty", "fortnite", "overwatch", "headshot", "flick", "awp"),
            creators=("Shroud", "ImperialHal", "s1mple", "aceu"),
            search_queries=("cs2 awp clutch", "apex legends movement", "warzone squad wipe"),
        ),
        re.compile(r"\b(?:cs2|csgo|counter-strike|apex\s+legends|warzone|overwatch|black\s+ops|fortnite)\b", re.I),
    ),
    (
        BrandProfile(
            brand_key="sub_hololive_vtuber",
            brand_id="sub_hololive_vtuber",
            name="Hololive VTuber Highlights",
            topic="Hololive EN JP ID VTubers & Live2D Streams",
            gaming=False,
            keywords=("hololive", "holoen", "holojp", "holoid", "vtuber", "live2d", "gawr gura", "pekora", "suisei", "calliope", "kobo", "fuwamoco", "kronii", "vrchat"),
            creators=("Hoshimachi Suisei", "Usada Pekora", "Mori Calliope", "Kobo Kanaeru", "Gawr Gura"),
            search_queries=("hololive funny clips", "vtuber stream moments"),
        ),
        re.compile(r"\b(?:hololive|holoen|holojp|holoid|vtuber|pekora|suisei|calliope|kobo|fuwamoco|kronii|gura|vrchat)\b", re.I),
    ),
    (
        BrandProfile(
            brand_key="sub_nba_nfl_sports",
            brand_id="sub_nba_nfl_sports",
            name="NBA & NFL Sports Debate",
            topic="Basketball, Football, Boxing & Sports Commentary",
            gaming=False,
            keywords=("nba", "nfl", "espn", "basketball", "football", "boxing", "playoffs", "dunk", "touchdown", "lebron", "quarterback", "sports debate", "g2g"),
            creators=("NBA", "NFL", "ESPN", "G2G Channel"),
            search_queries=("nba playoff highlights", "nfl debate clips"),
        ),
        re.compile(r"\b(?:nba|nfl|espn|basketball|touchdown|playoffs|lebron|quarterback|boxing|madden|g2g)\b", re.I),
    ),
    (
        BrandProfile(
            brand_key="sub_irl_travel_stream",
            brand_id="sub_irl_travel_stream",
            name="IRL Travel & Streamer Chaos",
            topic="Live IRL Streams, World Travel & Creator Reactions",
            gaming=False,
            keywords=("ishowspeed", "speed", "irl", "travel", "kai cenat", "adin ross", "just chatting", "world tour", "vlog", "reaction", "street"),
            creators=("IShowSpeed", "Kai Cenat", "Adin Ross"),
            search_queries=("ishowspeed irl travel", "irl stream funny moments"),
        ),
        re.compile(r"\b(?:ishowspeed|kaicenat|kai\s+cenat|adin\s+ross|irl|travel|tour|expedia)\b", re.I),
    ),
)

_R2_HOLDOUT_BRANDS_DEFAULT: tuple[str, ...] = ("mobile_moba", "open_world_sandbox")


def strip_topic_from_item_text(row: Mapping[str, Any]) -> str:
    """Rebuild ``item_text`` WITHOUT ``| topic:`` so train/val 100% match ``eval.py`` and real FYP phone feeds."""
    cap = clean_text(str(row.get("caption") or ""), 320)
    return format_feed_item_text(
        platform=str(row.get("platform") or ""),
        author=str(row.get("author") or ""),
        display_name=str(row.get("display_name") or ""),
        caption=cap,
        hashtags=extract_hashtags(cap),
        audio=str(row.get("audio") or ""),
        search_topic="",
        ocr_text=str(row.get("ocr_text") or ""),
    )


def _expand_r2_hard_negatives(
    rng: random.Random,
    *,
    ad_count: int = 900,
    cosplay_count: int = 700,
    off_niche_count: int = 900,
) -> list[dict[str, Any]]:
    """Generate diverse Round-2 ad, cosplay, and off-niche/homonym hard negatives (standard + sparse)."""
    out: list[dict[str, Any]] = []
    platforms = ("tiktok", "instagram", "youtube")

    # 1. Realistic niche-bait & TikTok Shop / IG sponsored / YT affiliate ads (including hashtag-free sparse ads!)
    ad_products = (
        "RGB mechanical keyboard for Valorant", "Hololive acrylic stand & plushie bundle",
        "wireless gaming headset with mic", "mobile phone cooling fan for MLBB and PUBG",
        "retro NBA basketball jersey limited drop", "ergonomic mesh gaming chair",
        "zero-sugar gamer energy hydration tub", "anime convention cosplay wig starter kit",
        "ultralight honeycomb FPS gaming mouse", "travel neck pillow & carry-on organizer",
        "portable 20000mAh fast charging powerbank", "vitamin C brightening face serum",
        "gaming desk LED neon light bar", "high-speed VPN subscription for gamers",
        "discounted game diamond top-up voucher", "cat-ear RGB streaming headphones",
        "capture card 4K60 for console streamers", "custom controller thumb grips",
    )
    ad_ctas = (
        "Tap the yellow basket below before stock runs out!",
        "Checkout keranjang kuning sekarang mumpung diskon 65% gratis ongkir!",
        "Paid partnership: use code SAVE30 at checkout for 30% off!",
        "Sponsored deal — tap Shop Now and claim your free voucher today!",
        "TikTok Shop flash sale ends tonight! Grab yours in the orange cart!",
        "Link in bio to order with free shipping worldwide!",
        "Install our partner app now and get $25 instant bonus!",
        "Limited restock alert! Click the yellow bag right now!",
    )
    ad_hooks = (
        "Stop scrolling if you play ranked!", "Best budget upgrade I found this week:",
        "Promo murah meriah hari ini!", "TikTok made me buy this:", "Restock alert!",
        "Why pay full price when you can grab this?", "Honest review — link in yellow cart:",
        "Huge flash deal:", "",
    )
    ad_tags = (
        "#tiktokshop #ad #sponsored #deal",
        "#keranjangkuning #tiktokshop #promo #diskon",
        "#shopnow #paidpartnership #affiliate",
        "#tiktokmademebuyit #flashsale #ad",
        "",  # Sparse hashtag-free ad so model never depends on hashtags!
        "",
    )
    for idx in range(ad_count):
        prod = rng.choice(ad_products)
        cta = rng.choice(ad_ctas)
        hook = rng.choice(ad_hooks)
        tags = rng.choice(ad_tags)
        author = f"r2hn_shop_{idx:04d}"
        cap = clean_text(f"{hook} {prod}. {cta} {tags}", 320)
        ocr = rng.choice(("SHOP NOW -60%", "YELLOW BASKET", "KERANJANG KUNING", "SPONSORED", "PAID PARTNERSHIP", ""))
        out.append({
            "platform": rng.choice(platforms),
            "author": author,
            "display_name": rng.choice((f"Deals Hub {idx}", f"Shop Official {idx}", "")),
            "caption": cap,
            "audio": rng.choice(("Promoted Music", "Sponsored Sound", f"original sound - {author}", "")),
            "ocr_text": ocr,
            "role": "ad",
            "bucket": "negative_ad",
            "ad_label": 1,
            "quality_label": 0,
            "is_sparse": not bool(tags),
            "source": "r2_hard_neg_ad",
            "clip_id": f"r2_ad_{idx:04d}",
        })

    # 2. Live-action cosplay / convention / wig / costest traps (VTuber, anime, FPS agents — standard + sparse!)
    cos_chars = (
        "Gawr Gura", "Hoshimachi Suisei", "Usada Pekora", "Sakura Miko", "Mori Calliope",
        "Houshou Marine", "Kobo Kanaeru", "Fuwamoco", "Ouro Kronii", "Ironmouse",
        "Shylily", "Jett from Valorant", "Viper Valorant", "Sage Valorant", "Ghost Call of Duty",
        "Hu Tao", "Raiden Shogun", "Hatsune Miku", "Makima", "Nezuko", "Frieren", "2B NieR",
    )
    cos_acts = (
        "cosplay wig styling tutorial step by step",
        "IRL cosplay makeup transformation before and after",
        "costest photoshoot backstage at",
        "sewing my handmade cosplay costume for",
        "trying on my new cosplay outfit in person for",
        "EVA foam prop build and armor painting for",
        "full convention cosplay walkaround at",
        "cosplay contact lens and eyeliner guide for",
    )
    cos_events = ("Anime Expo", "Comic Con", "Comiket", "AFA Singapore", "Cosplay Matsuri", "Anime NYC", "the convention")
    cos_tags = (
        "#cosplay #cosplayer #irlcosplay #costest",
        "#cosplaymakeup #wigstyling #animeexpo",
        "#cosplaygirl #convention #cosplay",
        "",  # Sparse hashtag-free cosplay!
        "",
    )
    for idx in range(cosplay_count):
        ch = rng.choice(cos_chars)
        act = rng.choice(cos_acts)
        ev = rng.choice(cos_events)
        tags = rng.choice(cos_tags)
        author = f"r2hn_cosplay_{idx:04d}"
        cap = clean_text(f"My {ch} {act} {ev}! {tags}", 320)
        ocr = rng.choice(("COSPLAY IRL", "COSTEST", "WIG TUTORIAL", "MAKEUP TRANSFORMATION", ""))
        out.append({
            "platform": rng.choice(platforms),
            "author": author,
            "display_name": rng.choice((f"Cosplay Studio {idx}", f"IRL Cosplay {idx}", "")),
            "caption": cap,
            "audio": rng.choice((f"original sound - {author}", "Trending Audio", "")),
            "ocr_text": ocr,
            "role": "cosplay",
            "bucket": "negative_cosplay",
            "ad_label": 0,
            "quality_label": 1,
            "is_sparse": not bool(tags),
            "source": "r2_hard_neg_cosplay",
            "clip_id": f"r2_cos_{idx:04d}",
        })

    # 3. Off-niche traps: non-VTuber anime/gacha, homonyms (holo/speed/timmy/g2g/clutch), lifestyle, pets, blank UI
    off_templates: tuple[tuple[str, str, str, int], ...] = (
        ("Genshin Impact Furina & Neuvillette Spiral Abyss floor 12 showcase C6R5 build", "gacha_edit", "GENSHIN IMPACT", 1),
        ("Honkai Star Rail Acheron team rotation memory of chaos 0-cycle clear", "hsr_clips", "HONKAI STAR RAIL", 1),
        ("Blue Archive Shiroko & Hina live2d lobby animation wallpaper edit", "ba_fanart", "BLUE ARCHIVE", 1),
        ("Zenless Zone Zero Ellen Joe combat combo guide and disc build", "zzz_guide", "", 1),
        ("Wuthering Waves Jinshi resonance liberation animation showcase", "wuwa_edits", "", 1),
        ("Fate Grand Order Artoria Saber Noble Phantasm 4K AMV edit", "anime_amv", "", 1),
        ("Demon Slayer Infinity Castle animation sakuga tribute edit", "anime_clips", "", 1),
        ("Jujutsu Kaisen Gojo vs Sukuna manga panel animation edit", "jjk_edits", "", 1),
        ("Holographic holo chrome gel nails tutorial with magnetic cat-eye polish", "holo_nails", "HOLO NAILS", 1),
        ("Opening a vintage holographic holo foil Pokemon booster pack pull", "holo_cards", "", 1),
        ("Highway dashcam driver ignores the 65 mph speed limit in heavy rain", "dashcam_daily", "", 1),
        ("Testing 5G fiber internet upload and download speed test on my router", "tech_speed", "SPEED TEST", 1),
        ("Timmy the golden retriever puppy steals my socks every single morning", "timmy_pup", "", 1),
        ("Timmy the tabby kitten learns how to climb the living room cat tree", "timmy_cat", "", 1),
        ("Sorry g2g gotta run to my dentist appointment talk later text story", "text_stories", "", 1),
        ("Styling a vintage black leather evening clutch handbag for wedding season", "fashion_ootd", "", 1),
        ("How to replace a worn manual transmission clutch pedal assembly at home", "auto_mechanic", "", 1),
        ("Double rainbow over the mountain valley after a summer thunderstorm", "nature_walks", "", 1),
        ("History documentary: how medieval castle siege towers actually worked", "history_docs", "", 1),
        ("15 minute crispy garlic butter salmon and asparagus weeknight dinner recipe", "home_kitchen", "EASY RECIPE", 1),
        ("No-bake matcha tiramisu dessert recipe with only four ingredients", "sweet_bakes", "", 1),
        ("12 minute morning pilates core and glutes workout at home no equipment", "pilates_fit", "", 1),
        ("Daily skincare routine for glass skin using gentle cleanser and sunscreen", "glow_routine", "", 1),
        ("Monthly budget breakdown and index fund investing tips for beginners", "money_tips", "", 1),
        ("Sleepy Scottish Fold kitten falls asleep inside a warm blanket", "cute_kittens", "", 1),
        ("Weekend pottery wheel throwing ceramic mug studio vlog", "clay_studio", "", 1),
        ("Loading video... please check your internet connection and retry", "ui_loader", "LOADING...", 0),
        ("No internet connection. Tap to refresh feed.", "ui_offline", "RETRY", 0),
    )
    off_tags = ("#fyp #viral #trending", "#daily #lifestyle", "", "", "")
    for idx in range(off_niche_count):
        base_cap, prefix, ocr_hint, qual = off_templates[idx % len(off_templates)]
        suffix = rng.choice(("", " Part 2!", " Watch till the end.", " Full breakdown.", " So satisfying."))
        tags = rng.choice(off_tags) if qual == 1 else ""
        author = f"r2hn_{prefix}_{idx:04d}"
        cap = clean_text(f"{base_cap}{suffix} {tags}", 320)
        out.append({
            "platform": rng.choice(platforms),
            "author": author,
            "display_name": "" if qual == 0 else f"Creator {idx}",
            "caption": cap,
            "audio": "" if qual == 0 else rng.choice((f"original sound - {author}", "Chill LoFi", "")),
            "ocr_text": ocr_hint if rng.random() < 0.45 else "",
            "role": "off_niche",
            "bucket": "negative_off_niche",
            "ad_label": 0,
            "quality_label": qual,
            "is_sparse": not bool(tags),
            "source": "r2_hard_neg_off_niche",
            "clip_id": f"r2_off_{idx:04d}",
        })

    return out


def enhance_r2_train_val_splits(
    data_dir: Path = DEFAULT_OUTPUT_DIR,
    *,
    seed: int = 20261218,
    holdout_brands: tuple[str, ...] = _R2_HOLDOUT_BRANDS_DEFAULT,
    ad_count: int = 900,
    cosplay_count: int = 700,
    off_niche_count: int = 900,
) -> dict[str, Any]:
    """Upgrade Round-1 train/val splits for Round 2 while keeping ``frozen_test/`` 100% immutable.

    Key Round-2 fixes baked into train/val:
    1. Rebuilds ``item_text`` WITHOUT ``| topic:`` on train/val/brand_holdout to match ``eval.py`` and real FYP feeds.
    2. Holds out ``holdout_brands`` (default: ``mobile_moba``, ``open_world_sandbox``) completely from ``train_text.jsonl``
       into ``val_brand_holdout_text.jsonl`` for realistic unseen-brand threshold calibration (0 overlap with train & frozen_test).
    3. Adds sparse cross-brand hard negatives (eliminating the "no hashtag/short caption = positive" shortcut).
    4. Adds train-side sub-brand positives + fine-grained cross-sub-brand negatives so the cross-encoder learns true semantic matching.
    5. Expands curated ad, cosplay, and off-niche/homonym hard negatives across train and val/brand_holdout.
    6. Re-verifies ``frozen_manifest.json`` SHA-256 and ``audit_zero_leakage`` (0 overlap across all axes).
    """
    from ml.niche_specialist.colab.env_bootstrap import verify_sha256_manifest

    rng = random.Random(seed)
    profiles = load_brand_profiles()
    frozen_dir = data_dir / FROZEN_TEST_SUBDIR
    frozen_manifest = frozen_dir / "frozen_manifest.json"
    if frozen_manifest.is_file():
        ok_pre, errs_pre = verify_sha256_manifest(frozen_dir, frozen_manifest)
        if not ok_pre:
            raise RuntimeError(f"Frozen holdout failed pre-check SHA-256 verification: {errs_pre}")

    frozen_text = read_jsonl(frozen_dir / "frozen_test_text.jsonl")
    frozen_vision = read_jsonl(frozen_dir / "frozen_test_vision.jsonl")
    if not frozen_text:
        raise FileNotFoundError(f"Missing frozen_test_text.jsonl at {frozen_dir}")

    # Load existing train/val (filter out any prior r2_* synthetic sources so re-runs stay clean)
    raw_train = [r for r in read_jsonl(data_dir / "train_text.jsonl") if not str(r.get("source") or "").startswith("r2_")]
    raw_val = [r for r in read_jsonl(data_dir / "val_text.jsonl") if not str(r.get("source") or "").startswith("r2_")]
    raw_bh = [r for r in read_jsonl(data_dir / "val_brand_holdout_text.jsonl") if not str(r.get("source") or "").startswith("r2_")]
    if raw_bh:
        raw_val.extend(raw_bh)

    holdout_set = {b.strip().lower() for b in holdout_brands if b.strip()}
    known_brands = sorted(k for k, p in profiles.items() if not p.unseen_holdout_brand)
    train_core_brands = [b for b in known_brands if b not in holdout_set]
    holdout_brand_list = [b for b in known_brands if b in holdout_set]

    def _forbidden_keys(rows: Sequence[Mapping[str, Any]]) -> tuple[set[str], set[str], set[str], set[str]]:
        grps = {str(r.get("group_id") or "") for r in rows if r.get("group_id")}
        crs = {
            norm_handle(str(r.get("author") or ""))
            for r in rows
            if norm_handle(str(r.get("author") or "")) not in ("", "unknown", "anon")
        }
        caps = {
            clean_text(str(r.get("caption") or ""), 200).lower()
            for r in rows
            if len(clean_text(str(r.get("caption") or ""), 200)) >= 24
        }
        sids = {str(r.get("sample_id") or "") for r in rows if r.get("sample_id")}
        return grps, crs, caps, sids

    fz_grps, fz_crs, fz_caps, fz_sids = _forbidden_keys(frozen_text)

    def _normalize_row(row: Mapping[str, Any], *, is_brand_holdout: bool = False) -> dict[str, Any]:
        rec = dict(row)
        rec["item_text"] = strip_topic_from_item_text(rec)
        rec["is_brand_holdout"] = bool(is_brand_holdout)
        return rec

    # Identify groups that are positive ONLY for holdout_brands (not positive for any core train brand),
    # and move those groups cleanly out of train into val_brand_holdout so brand-holdout gets rich positives
    # while keeping ZERO group/creator overlap with train!
    core_pos_grps = {
        str(r.get("group_id") or "")
        for r in raw_train
        if int(r.get("niche_label", 0)) == 1 and str(r.get("brand_key") or "") not in holdout_set
    }
    core_pos_crs = {
        norm_handle(str(r.get("author") or ""))
        for r in raw_train
        if int(r.get("niche_label", 0)) == 1
        and str(r.get("brand_key") or "") not in holdout_set
        and norm_handle(str(r.get("author") or "")) not in ("", "unknown", "anon")
    }
    holdout_only_grps = {
        str(r.get("group_id") or "")
        for r in raw_train
        if int(r.get("niche_label", 0)) == 1
        and str(r.get("brand_key") or "") in holdout_set
        and str(r.get("group_id") or "") not in core_pos_grps
        and norm_handle(str(r.get("author") or "")) not in core_pos_crs
    }
    holdout_only_crs = {
        norm_handle(str(r.get("author") or ""))
        for r in raw_train
        if str(r.get("group_id") or "") in holdout_only_grps
        and norm_handle(str(r.get("author") or "")) not in ("", "unknown", "anon")
    }

    # Partition base train into core-train vs brand-holdout val
    train_rows: list[dict[str, Any]] = []
    bh_candidates_from_train: list[dict[str, Any]] = []
    for r in raw_train:
        bk = str(r.get("brand_key") or "")
        gid = str(r.get("group_id") or "")
        cr = norm_handle(str(r.get("author") or ""))
        if gid in holdout_only_grps or (cr and cr in holdout_only_crs):
            if bk in holdout_set and int(r.get("niche_label", 0)) == 1:
                bh_candidates_from_train.append(_normalize_row(r, is_brand_holdout=True))
            continue
        if bk in holdout_set:
            continue
        train_rows.append(_normalize_row(r, is_brand_holdout=False))

    val_known_rows: list[dict[str, Any]] = []
    val_bh_rows: list[dict[str, Any]] = []
    for r in raw_val:
        bk = str(r.get("brand_key") or "")
        if bk in holdout_set:
            val_bh_rows.append(_normalize_row(r, is_brand_holdout=True))
        else:
            val_known_rows.append(_normalize_row(r, is_brand_holdout=False))

    # Keep only brand-holdout positives from old train whose group/creator/caption NEVER appear in core train or frozen_test
    tr_grps, tr_crs, tr_caps, _ = _forbidden_keys(train_rows)
    for r in bh_candidates_from_train:
        gid = str(r.get("group_id") or "")
        cr = norm_handle(str(r.get("author") or ""))
        cp = clean_text(str(r.get("caption") or ""), 200).lower()
        if gid in tr_grps or gid in fz_grps:
            continue
        if cr and (cr in tr_crs or cr in fz_crs):
            continue
        if len(cp) >= 24 and (cp in tr_caps or cp in fz_caps):
            continue
        val_bh_rows.append(r)

    seen_ids: set[str] = {
        str(r.get("sample_id") or "")
        for r in (*train_rows, *val_known_rows, *val_bh_rows, *frozen_text)
    }

    def _make_pair(
        *,
        split_tag: str,
        prof: BrandProfile,
        src_row: Mapping[str, Any],
        niche_label: int,
        ad_label: int,
        quality_label: int,
        bucket: str,
        source: str,
        is_sparse: bool,
        is_brand_holdout: bool,
    ) -> dict[str, Any] | None:
        cap = clean_text(str(src_row.get("caption") or ""), 320)
        author = norm_handle(str(src_row.get("author") or ""))
        disp = clean_text(str(src_row.get("display_name") or ""), 80)
        audio = clean_text(str(src_row.get("audio") or ""), 100)
        ocr = clean_text(str(src_row.get("ocr_text") or ""), 180)
        plat = str(src_row.get("platform") or "tiktok").lower()
        gid = str(src_row.get("group_id") or make_group_id(author=author, clip_id=str(src_row.get("clip_id") or ""), caption=cap))
        sid = stable_hash_id("r2", split_tag, prof.brand_key, gid, bucket, cap[:120], author, str(int(is_sparse)), length=16)
        if sid in seen_ids or sid in fz_sids:
            return None
        seen_ids.add(sid)
        item_text = format_feed_item_text(
            platform=plat,
            author=author,
            display_name=disp,
            caption=cap,
            hashtags=extract_hashtags(cap),
            audio=audio,
            search_topic="",
            ocr_text=ocr,
        )
        rec = TextSample(
            sample_id=sid,
            group_id=gid,
            brand_key=prof.brand_key,
            brand_summary=prof.summary_text(),
            item_text=item_text,
            platform=plat,
            author=author,
            display_name=disp,
            caption=cap,
            audio=audio,
            ocr_text=ocr,
            niche_label=int(niche_label),
            ad_sponsor_label=int(ad_label),
            quality_label=int(quality_label),
            bucket=bucket,
            source=source,
            is_caption_sparse=bool(is_sparse),
            is_unseen_brand=False,
            extra_keywords=prof.keywords[:15],
        ).to_dict()
        rec["is_brand_holdout"] = bool(is_brand_holdout)
        return rec

    def _brands_overlap(b1: str, b2: str) -> bool:
        if b1 == b2:
            return True
        if {b1, b2} <= {"42637bcb", "fps_esports"}:
            return True
        if {b1, b2} <= {"a3fbbea9", "unseen_indie_vtuber_en"}:
            return True
        return False

    # 1. Enrich TRAIN with:
    #    (a) Sparse cross-brand hard negatives (fixes "no hashtag = positive" shortcut!)
    #    (b) Additional standard cross-brand hard negatives
    #    (c) Sub-brand positives + cross-sub-brand hard negatives (forces true brand-summary semantic cross-attention!)
    train_additions: list[dict[str, Any]] = []
    sub_profiles_all = [sp for sp, _ in R2_SUB_BRAND_PROFILES]
    for r in list(train_rows):
        bkey = str(r.get("brand_key") or "")
        bucket = str(r.get("bucket") or "")
        if bucket == "positive_sparse":
            alt = [b for b in train_core_brands if not _brands_overlap(bkey, b)]
            for neg_b in rng.sample(alt, k=min(2, len(alt))):
                pair = _make_pair(
                    split_tag="train",
                    prof=profiles[neg_b],
                    src_row=r,
                    niche_label=0,
                    ad_label=0,
                    quality_label=int(r.get("quality_label", 1)),
                    bucket="negative_cross_brand",
                    source="r2_sparse_cross_brand",
                    is_sparse=True,
                    is_brand_holdout=False,
                )
                if pair is not None:
                    train_additions.append(pair)
        elif bucket == "positive_standard":
            alt = [b for b in train_core_brands if not _brands_overlap(bkey, b)]
            if alt:
                neg_b = rng.choice(alt)
                pair = _make_pair(
                    split_tag="train",
                    prof=profiles[neg_b],
                    src_row=r,
                    niche_label=0,
                    ad_label=0,
                    quality_label=int(r.get("quality_label", 1)),
                    bucket="negative_cross_brand",
                    source="r2_extra_cross_brand",
                    is_sparse=False,
                    is_brand_holdout=False,
                )
                if pair is not None:
                    train_additions.append(pair)

            # Sub-brand semantic diversity on ~35% of matching standard positives
            if rng.random() < 0.35:
                blob = f"{r.get('author', '')} {r.get('caption', '')} {r.get('ocr_text', '')}"
                matched_subs = [sp for sp, pat in R2_SUB_BRAND_PROFILES if pat.search(blob)]
                if len(matched_subs) == 1:
                    pos_sp = matched_subs[0]
                    p_pos = _make_pair(
                        split_tag="train",
                        prof=pos_sp,
                        src_row=r,
                        niche_label=1,
                        ad_label=0,
                        quality_label=int(r.get("quality_label", 1)),
                        bucket="positive_standard",
                        source="r2_sub_brand_pos",
                        is_sparse=False,
                        is_brand_holdout=False,
                    )
                    if p_pos is not None:
                        train_additions.append(p_pos)
                    neg_subs = [sp for sp in sub_profiles_all if sp.brand_key != pos_sp.brand_key]
                    if neg_subs:
                        neg_sp = rng.choice(neg_subs)
                        p_neg = _make_pair(
                            split_tag="train",
                            prof=neg_sp,
                            src_row=r,
                            niche_label=0,
                            ad_label=0,
                            quality_label=int(r.get("quality_label", 1)),
                            bucket="negative_cross_brand",
                            source="r2_sub_brand_cross_neg",
                            is_sparse=False,
                            is_brand_holdout=False,
                        )
                        if p_neg is not None:
                            train_additions.append(p_neg)
    train_rows.extend(train_additions)

    # 2. Enrich VAL (known brands) with sparse cross-brand negatives
    val_known_add: list[dict[str, Any]] = []
    for r in list(val_known_rows):
        if r.get("bucket") == "positive_sparse":
            bkey = str(r.get("brand_key") or "")
            alt = [b for b in train_core_brands if not _brands_overlap(bkey, b)]
            for neg_b in rng.sample(alt, k=min(2, len(alt))):
                pair = _make_pair(
                    split_tag="val",
                    prof=profiles[neg_b],
                    src_row=r,
                    niche_label=0,
                    ad_label=0,
                    quality_label=int(r.get("quality_label", 1)),
                    bucket="negative_cross_brand",
                    source="r2_sparse_cross_brand",
                    is_sparse=True,
                    is_brand_holdout=False,
                )
                if pair is not None:
                    val_known_add.append(pair)
    val_known_rows.extend(val_known_add)

    # 3. Enrich VAL_BRAND_HOLDOUT (unseen calibration brands: mobile_moba + open_world_sandbox)
    #    with hard cross-brand negatives (using val_known positives + inter-holdout pairs) & veto negatives!
    val_bh_add: list[dict[str, Any]] = []
    if holdout_brand_list:
        # Pair holdout positives against the OTHER holdout brand as gaming-vs-gaming cross-brand negative
        for r in list(val_bh_rows):
            if int(r.get("niche_label", 0)) == 1:
                bkey = str(r.get("brand_key") or "")
                other_hb = [b for b in holdout_brand_list if b != bkey]
                for neg_b in other_hb:
                    pair = _make_pair(
                        split_tag="val_bh",
                        prof=profiles[neg_b],
                        src_row=r,
                        niche_label=0,
                        ad_label=0,
                        quality_label=int(r.get("quality_label", 1)),
                        bucket="negative_cross_brand",
                        source="r2_bh_inter_cross_brand",
                        is_sparse=bool(r.get("is_caption_sparse")),
                        is_brand_holdout=True,
                    )
                    if pair is not None:
                        val_bh_add.append(pair)

        # Pair val_known positives (already disjoint from train & frozen_test!) against holdout brands
        seen_val_pos_gid: set[tuple[str, str]] = set()
        for r in val_known_rows:
            if int(r.get("niche_label", 0)) != 1:
                continue
            key_g = (str(r.get("group_id") or ""), str(r.get("bucket") or ""))
            if key_g in seen_val_pos_gid:
                continue
            seen_val_pos_gid.add(key_g)
            for neg_b in holdout_brand_list:
                # Skip Speed GTA V items against open_world_sandbox to avoid label noise
                if str(r.get("brand_key")) == "a271b3cb" and neg_b == "open_world_sandbox" and "gta" in str(r.get("caption") or "").lower():
                    continue
                pair = _make_pair(
                    split_tag="val_bh",
                    prof=profiles[neg_b],
                    src_row=r,
                    niche_label=0,
                    ad_label=0,
                    quality_label=int(r.get("quality_label", 1)),
                    bucket="negative_cross_brand",
                    source="r2_bh_cross_brand",
                    is_sparse=bool(r.get("is_caption_sparse")),
                    is_brand_holdout=True,
                )
                if pair is not None:
                    val_bh_add.append(pair)

        # Pair val_known veto negatives (ad/cosplay/off_niche) against holdout brands
        seen_val_veto: set[str] = set()
        for r in val_known_rows:
            if str(r.get("bucket") or "") not in ("negative_ad", "negative_cosplay", "negative_off_niche"):
                continue
            gid = str(r.get("group_id") or "")
            if gid in seen_val_veto:
                continue
            seen_val_veto.add(gid)
            for hb in holdout_brand_list:
                pair = _make_pair(
                    split_tag="val_bh",
                    prof=profiles[hb],
                    src_row=r,
                    niche_label=0,
                    ad_label=int(r.get("ad_sponsor_label", 0)),
                    quality_label=int(r.get("quality_label", 1)),
                    bucket=str(r.get("bucket")),
                    source="r2_bh_veto_neg",
                    is_sparse=bool(r.get("is_caption_sparse")),
                    is_brand_holdout=True,
                )
                if pair is not None:
                    val_bh_add.append(pair)
    val_bh_rows.extend(val_bh_add)

    # 4. Expand Round-2 curated hard negatives (80% train / 20% val + val_brand_holdout, unique groups!)
    r2_hn = _expand_r2_hard_negatives(
        rng,
        ad_count=ad_count,
        cosplay_count=cosplay_count,
        off_niche_count=off_niche_count,
    )
    for item in r2_hn:
        gid = make_group_id(author=item["author"], clip_id=item["clip_id"], caption=item["caption"])
        cp = clean_text(item["caption"], 200).lower()
        if gid in fz_grps or item["author"] in fz_crs or (len(cp) >= 24 and cp in fz_caps):
            continue
        item["group_id"] = gid
        # Deterministic 80% train / 20% val+brand_holdout split by group_id (0% overlap!)
        split_bucket = assign_group_split(gid, is_unseen_brand=False, seed=seed + 7, val_ratio=0.20, test_ratio=0.0)
        if split_bucket == "train":
            chosen = rng.sample(train_core_brands, k=min(3, len(train_core_brands)))
            if item["bucket"] == "negative_cosplay" and "a3fbbea9" in train_core_brands and "a3fbbea9" not in chosen:
                chosen[0] = "a3fbbea9"
            for bk in chosen:
                pair = _make_pair(
                    split_tag="train",
                    prof=profiles[bk],
                    src_row=item,
                    niche_label=0,
                    ad_label=int(item["ad_label"]),
                    quality_label=int(item["quality_label"]),
                    bucket=str(item["bucket"]),
                    source=str(item["source"]),
                    is_sparse=bool(item["is_sparse"]),
                    is_brand_holdout=False,
                )
                if pair is not None:
                    train_rows.append(pair)
        else:
            # Put in both known-brand val and brand-holdout val (same val-side group, strictly disjoint from train & frozen_test!)
            chosen_known = rng.sample(train_core_brands, k=min(2, len(train_core_brands)))
            if item["bucket"] == "negative_cosplay" and "a3fbbea9" in train_core_brands and "a3fbbea9" not in chosen_known:
                chosen_known[0] = "a3fbbea9"
            for bk in chosen_known:
                pair = _make_pair(
                    split_tag="val",
                    prof=profiles[bk],
                    src_row=item,
                    niche_label=0,
                    ad_label=int(item["ad_label"]),
                    quality_label=int(item["quality_label"]),
                    bucket=str(item["bucket"]),
                    source=str(item["source"]),
                    is_sparse=bool(item["is_sparse"]),
                    is_brand_holdout=False,
                )
                if pair is not None:
                    val_known_rows.append(pair)
            for hb in holdout_brand_list:
                pair = _make_pair(
                    split_tag="val_bh",
                    prof=profiles[hb],
                    src_row=item,
                    niche_label=0,
                    ad_label=int(item["ad_label"]),
                    quality_label=int(item["quality_label"]),
                    bucket=str(item["bucket"]),
                    source=str(item["source"]),
                    is_sparse=bool(item["is_sparse"]),
                    is_brand_holdout=True,
                )
                if pair is not None:
                    val_bh_rows.append(pair)

    # 5. Enforce strict zero-leakage between train, (val + val_brand_holdout), and frozen_test!
    combined_val = val_known_rows + val_bh_rows
    cleaned = _enforce_strict_zero_leakage({"train": train_rows, "val": combined_val, "frozen_test": frozen_text})
    clean_train = [r for r in cleaned["train"] if str(r.get("brand_key") or "") not in holdout_set]
    clean_val_all = cleaned["val"]
    clean_val_known = [r for r in clean_val_all if not bool(r.get("is_brand_holdout"))]
    clean_val_bh = [r for r in clean_val_all if bool(r.get("is_brand_holdout"))]

    text_audit = audit_zero_leakage(clean_train, clean_val_all, frozen_text)
    bh_audit = audit_zero_leakage(clean_train, clean_val_bh, frozen_text)
    if not text_audit["passed"]:
        raise RuntimeError(f"Round-2 text zero-leakage audit FAILED: {text_audit}")
    if not bh_audit["passed"]:
        raise RuntimeError(f"Round-2 brand-holdout zero-leakage audit FAILED: {bh_audit}")
    if any(str(r.get("brand_key") or "") in holdout_set for r in clean_train):
        raise RuntimeError(f"Holdout brands {sorted(holdout_set)} leaked into train_text!")

    # Write ONLY train/val/brand_holdout + stats + dataset_manifest (NEVER touch frozen_test/!)
    write_jsonl(data_dir / "train_text.jsonl", clean_train)
    write_jsonl(data_dir / "val_text.jsonl", clean_val_known)
    write_jsonl(data_dir / "val_brand_holdout_text.jsonl", clean_val_bh)

    train_vision = read_jsonl(data_dir / "train_vision.jsonl")
    val_vision = read_jsonl(data_dir / "val_vision.jsonl")
    vision_audit = audit_zero_leakage(train_vision, val_vision, frozen_vision)
    if not vision_audit["passed"]:
        raise RuntimeError(f"Vision zero-leakage audit FAILED: {vision_audit}")

    all_text = clean_train + clean_val_known + clean_val_bh + frozen_text
    all_vis = train_vision + val_vision + frozen_vision
    stats = {
        "generated_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "round": 2,
        "seed": seed,
        "brand_holdout_calibration_brands": sorted(holdout_brand_list),
        "topic_field_stripped_train_val": True,
        "text_counts": {
            "train": len(clean_train),
            "val": len(clean_val_known),
            "val_brand_holdout": len(clean_val_bh),
            "frozen_test": len(frozen_text),
        },
        "text_total": len(all_text),
        "vision_counts": {
            "train": len(train_vision),
            "val": len(val_vision),
            "frozen_test": len(frozen_vision),
        },
        "vision_total": len(all_vis),
        "text_by_source": dict(Counter(r["source"] for r in all_text)),
        "text_by_bucket": dict(Counter(r["bucket"] for r in all_text)),
        "text_train_by_bucket": dict(Counter(r["bucket"] for r in clean_train)),
        "text_val_by_bucket": dict(Counter(r["bucket"] for r in clean_val_known)),
        "text_val_brand_holdout_by_bucket": dict(Counter(r["bucket"] for r in clean_val_bh)),
        "text_by_brand": dict(Counter(r["brand_key"] for r in all_text)),
        "vision_by_class": dict(Counter(r["visual_class"] for r in all_vis)),
        "vision_by_source": dict(Counter(r["source"] for r in all_vis)),
        "text_leakage_audit": text_audit,
        "brand_holdout_leakage_audit": bh_audit,
        "vision_leakage_audit": vision_audit,
        "colab_vision_download_ready": sum(1 for r in train_vision + val_vision if r.get("image_url")),
    }
    stats_path = data_dir / "harvest_stats.json"
    stats_path.write_text(json.dumps(stats, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    # Update dataset_manifest.json (strictly excludes frozen_test/)
    train_val_files = [
        data_dir / "train_text.jsonl",
        data_dir / "val_text.jsonl",
        data_dir / "val_brand_holdout_text.jsonl",
        data_dir / "train_vision.jsonl",
        data_dir / "val_vision.jsonl",
        stats_path,
    ]
    ds_manifest = {
        "schema_version": 1,
        "generated_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "specialist": "m1_niche",
        "round": 2,
        "file_count": len(train_val_files),
        "total_bytes": sum(p.stat().st_size for p in train_val_files),
        "metadata": {
            "text_train": len(clean_train),
            "text_val": len(clean_val_known),
            "text_val_brand_holdout": len(clean_val_bh),
            "vision_train": len(train_vision),
            "vision_val": len(val_vision),
            "brand_holdout_calibration_brands": sorted(holdout_brand_list),
            "frozen_test_excluded": True,
        },
        "files": [
            {"path": p.relative_to(data_dir).as_posix(), "size_bytes": int(p.stat().st_size), "sha256": _sha256_file(p)}
            for p in sorted(train_val_files)
        ],
    }
    (data_dir / "dataset_manifest.json").write_text(json.dumps(ds_manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    # Post-verify frozen_manifest.json unchanged byte-for-byte
    if frozen_manifest.is_file():
        ok_post, errs_post = verify_sha256_manifest(frozen_dir, frozen_manifest)
        if not ok_post:
            raise RuntimeError(f"Frozen holdout modified unexpectedly: {errs_post}")

    return stats


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Harvest local + free public multi-niche datasets for M1.")
    ap.add_argument("--robotapp-data-dir", type=Path, default=DEFAULT_ROBOTAPP_DATA_DIR)
    ap.add_argument("--clipmaker-data-dir", type=Path, default=DEFAULT_CLIPMAKER_DATA_DIR)
    ap.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    ap.add_argument("--offline", action="store_true", help="Skip public Twitch/YouTube/HF requests (local files only)")
    ap.add_argument("--enhance-r2", action="store_true", help="Enhance copied Round-1 train/val splits for Round 2 without touching frozen_test/")
    ap.add_argument("--seed", type=int, default=20261217)
    ap.add_argument("--target-min-text-pairs", type=int, default=26000)
    args = ap.parse_args(argv)

    if args.enhance_r2:
        stats = enhance_r2_train_val_splits(data_dir=args.output_dir, seed=args.seed)
        print(json.dumps({
            "round": 2,
            "text_counts": stats["text_counts"],
            "vision_counts": stats["vision_counts"],
            "text_train_by_bucket": stats["text_train_by_bucket"],
            "text_val_by_bucket": stats["text_val_by_bucket"],
            "text_val_brand_holdout_by_bucket": stats["text_val_brand_holdout_by_bucket"],
            "brand_holdout_calibration_brands": stats["brand_holdout_calibration_brands"],
            "text_leakage_passed": stats["text_leakage_audit"]["passed"],
            "brand_holdout_leakage_passed": stats["brand_holdout_leakage_audit"]["passed"],
            "vision_leakage_passed": stats["vision_leakage_audit"]["passed"],
        }, indent=2))
        return 0

    stats, _ = run_harvest(
        robotapp_data_dir=args.robotapp_data_dir,
        clipmaker_data_dir=args.clipmaker_data_dir,
        output_dir=args.output_dir,
        offline=args.offline,
        seed=args.seed,
        target_min_text_pairs=args.target_min_text_pairs,
    )
    print(json.dumps({
        "text_total": stats["text_total"],
        "text_counts": stats["text_counts"],
        "vision_total": stats["vision_total"],
        "vision_counts": stats["vision_counts"],
        "text_leakage_passed": stats["text_leakage_audit"]["passed"],
        "vision_leakage_passed": stats["vision_leakage_audit"]["passed"],
    }, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

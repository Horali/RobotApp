"""Per-brand creator lists for niche detection and seed-and-steer search (warmup fix S2, 2026-12-13).

Built by hand (read only) from ClipMaker ``presets/streamers/*.json`` (login + display name) and the
``warmup.db`` ``personas`` table (niche keywords + search queries), because the live brands' personas
(jordan, kai, hoops_debate_guy, marcus_2) are in the database, not in ``presets/warmup/personas.json``.
RobotApp never reads ClipMaker files at run time.

Public API for S3 (search, seed and steer):
- ``is_niche(text, brand, extra_keywords=None) -> bool``
- ``niche_terms(brand, extra_keywords=None) -> set[str]``
- ``seed_creators(brand)``: ranked seed searches with a name, handle, and role.
- ``platform_seed_allowlist(brand, platform)``: platform-specific identities by normalized handle.

The niche classifier uses the generic creator list and brand keywords. The platform lists supply
verified search targets. A creator handle that contains the main handle (for example
``ishowspeedclips``) also counts as a fan page.
"""

from __future__ import annotations

import re
from typing import Any

from .plan import GAMING_WORDS, OFF_LIMITS_BRANDS, niche_match, norm_handle

# brand_key (first 8 hex of the brand id) -> creator list.
BRANDS: dict[str, dict[str, Any]] = {
    "a271b3cb": {
        "names": ("speed expedia clips", "ishowspeed", "speed"),
        "main": {"name": "IShowSpeed", "handle": "ishowspeed"},
        "fan_pages": [],
        "related": [
            {"name": "Kai Cenat", "handle": "kaicenat"},
            {"name": "Adin Ross", "handle": "adinross"},
        ],
        "keywords": ("ishowspeed", "ishow speed", "speed", "expedia", "speed stream"),
        "gaming": True,
    },
    "42637bcb": {
        "names": ("timmy clips", "skiimasktimmy", "timmy"),
        "main": {"name": "SkiiMaskTimmy", "handle": "skiimasktimmy"},
        "fan_pages": [],
        "related": [{"name": "Jynxzi", "handle": "jynxzi"}],
        "keywords": ("skiimasktimmy", "skiimask timmy", "timmy", "extraction shooter", "pistol only"),
        "gaming": True,
    },
    "f3a1aa5a": {
        "names": ("g2gchannel clips", "g2gchannel", "g2g"),
        "main": {"name": "G2G Channel", "handle": "theg2gchannel"},
        "fan_pages": [],
        "related": [{"name": "Grind to Glory", "handle": ""}],
        "keywords": (
            "g2g", "g2g channel", "theg2gchannel", "grind to glory", "nba", "nfl", "college football", "boxing",
            "sports debate", "watch party", "hot takes",
        ),
        "gaming": False,
    },
    "a3fbbea9": {
        "names": ("vtubers clips", "vtubers"),
        "main": {"name": "vtubers", "handle": ""},
        "fan_pages": [],
        "related": [
            {"name": "hololive", "handle": ""},
            {"name": "NIJISANJI", "handle": ""},
        ],
        "keywords": ("vtuber", "vtubers", "hololive", "holo", "nijisanji", "vtuber debut", "vtuber clips"),
        "gaming": False,
        "platform_seeds": {
            "tiktok": [
                {
                    "name": "hololive", "handle": "suisei_hosimati_hololive", "role": "related",
                    "alternate_handles": (
                        "hololive_official", "hololive_en", "hololiveid_official",
                        "houshoumarine_hololivejp", "nekomataokayu_hololive", "fbkfoxhololive",
                        "sakamatachloe_hololive", "azki_hololive",
                    ),
                },
                {"name": "hololive", "handle": "hololive_official", "role": "related"},
                {"name": "hololive English", "handle": "hololive_en"},
                {"name": "hololive Indonesia", "handle": "hololiveid_official"},
                {"name": "Houshou Marine", "handle": "houshoumarine_hololivejp"},
                {"name": "Nekomata Okayu", "handle": "nekomataokayu_hololive"},
                {"name": "Shirakami Fubuki", "handle": "fbkfoxhololive"},
                {"name": "Sakamata Chloe", "handle": "sakamatachloe_hololive"},
                {"name": "AZKi", "handle": "azki_hololive"},
                {"name": "Kobo Kanaeru", "handle": "kobokanaeru"},
                {"name": "Kureiji Ollie", "handle": "oll13k"},
                {"name": "Vestia Zeta", "handle": "vestiazeta"},
                {"name": "Kaela Kovalskia", "handle": "kaelakovalskia"},
                {"name": "Moona Hoshinova", "handle": "moonahoshinova_holoid"},
                {"name": "Ayunda Risu", "handle": "ayundarisuch"},
                {"name": "Pavolia Reine", "handle": "pavoliareine_holoid"},
                {"name": "Mori Calliope", "handle": "moricalliope"},
                {"name": "Gawr Gura", "handle": "gawrgura"},
                {"name": "Koseki Bijou", "handle": "kosekibijou"},
                {"name": "Ouro Kronii", "handle": "ourokronii_holoen"},
                {"name": "Hakos Baelz", "handle": "hakosbaelz_holoen"},
                {"name": "NIJISANJI", "handle": "nijisanji_official"},
            ],
            "youtube": [
                {
                    "name": "hololive", "handle": "hololive", "role": "related",
                    "verified_title": "hololive ホロライブ - VTuber Group",
                    "alternate_handles": ("hololiveEnglish", "hololiveIndonesia"),
                    "legacy_alternate_handles": ("hololiveEnglish",),
                },
                {
                    "name": "hololive English", "handle": "hololiveEnglish",
                    "verified_title": "hololive English",
                },
                {
                    "name": "hololive Indonesia", "handle": "hololiveIndonesia",
                    "verified_title": "hololive Indonesia",
                },
                {
                    "name": "Mori Calliope", "handle": "MoriCalliope",
                    "verified_title": "Mori Calliope Ch. hololive-EN",
                },
                {
                    "name": "Koseki Bijou", "handle": "KosekiBijou",
                    "verified_title": "Koseki Bijou Ch. hololive-EN",
                },
                {
                    "name": "FUWAMOCO", "handle": "FUWAMOCOch",
                    "verified_title": "FUWAMOCO Ch. hololive-EN",
                },
                {
                    "name": "Nerissa Ravencroft", "handle": "NerissaRavencroft",
                    "verified_title": "Nerissa Ravencroft Ch. hololive-EN",
                },
                {
                    "name": "Ouro Kronii", "handle": "OuroKronii",
                    "verified_title": "Ouro Kronii Ch. hololive-EN",
                },
                {
                    "name": "Hakos Baelz", "handle": "HakosBaelz",
                    "verified_title": "Hakos Baelz Ch. hololive-EN",
                },
                {
                    "name": "Takanashi Kiara", "handle": "TakanashiKiara",
                    "verified_title": "Takanashi Kiara Ch. hololive-EN",
                },
                {
                    "name": "Gawr Gura", "handle": "gawrgura",
                    "verified_title": "Gawr Gura Ch. hololive-EN",
                },
                {
                    "name": "IRyS", "handle": "IRyS",
                    "verified_title": "IRyS Ch. hololive-EN",
                },
                {
                    "name": "Ninomae Ina'nis", "handle": "NinomaeInanis",
                    "verified_title": "Ninomae Ina'nis Ch. hololive-EN",
                },
                {
                    "name": "Shiori Novella", "handle": "ShioriNovella",
                    "verified_title": "Shiori Novella Ch. hololive-EN",
                },
                {
                    "name": "Elizabeth Rose Bloodflame", "handle": "ElizabethRoseBloodflame",
                    "verified_title": "Elizabeth Rose Bloodflame Ch. hololive-EN",
                },
                {
                    "name": "Gigi Murin", "handle": "GigiMurin",
                    "verified_title": "Gigi Murin Ch. hololive-EN",
                },
                {
                    "name": "Raora Panthera", "handle": "RaoraPanthera",
                    "verified_title": "Raora Panthera Ch. hololive-EN",
                },
                {
                    "name": "Kobo Kanaeru", "handle": "KoboKanaeru",
                    "verified_title": "Kobo Kanaeru Ch. hololive-ID",
                },
                {
                    "name": "Kureiji Ollie", "handle": "KureijiOllie",
                    "verified_title": "Kureiji Ollie Ch. hololive-ID",
                },
                {
                    "name": "Vestia Zeta", "handle": "VestiaZeta",
                    "verified_title": "Vestia Zeta Ch. hololive-ID",
                },
                {
                    "name": "Kaela Kovalskia", "handle": "KaelaKovalskia",
                    "verified_title": "Kaela Kovalskia Ch. hololive-ID",
                },
                {
                    "name": "Moona Hoshinova", "handle": "MoonaHoshinova",
                    "verified_title": "Moona Hoshinova hololive-ID",
                },
                {
                    "name": "Ayunda Risu", "handle": "ayunda_risu",
                    "verified_title": "Ayunda Risu Ch. hololive-ID",
                },
                {
                    "name": "Hoshimachi Suisei", "handle": "HoshimachiSuisei",
                    "verified_title": "Suisei Channel",
                },
                {
                    "name": "Usada Pekora", "handle": "UsadaPekora",
                    "verified_title": "Pekora Ch. 兎田ぺこら",
                },
                {
                    "name": "Houshou Marine", "handle": "HoushouMarine",
                    "verified_title": "Marine Ch. 宝鐘マリン",
                },
                {
                    "name": "Sakura Miko", "handle": "SakuraMiko",
                    "verified_title": "Miko Ch. さくらみこ",
                },
                {
                    "name": "Shirakami Fubuki", "handle": "ShirakamiFubuki",
                    "verified_title": "フブキCh。白上フブキ",
                },
                {
                    "name": "Takopon Clips", "handle": "takoponclips", "role": "fan_page",
                    "verified_title": "Takopon Clips",
                },
                {
                    "name": "Kowkarot", "handle": "Kowkarot", "role": "fan_page",
                    "verified_title": "Kowkarot",
                },
                {
                    "name": "Sushi Clips", "handle": "SushiHololiveClips", "role": "fan_page",
                    "verified_title": "Sushi Clips",
                },
                {
                    "name": "Vtube Tengoku", "handle": "VTengoku", "role": "fan_page",
                    "verified_title": "Vtube Tengoku",
                },
                {
                    "name": "Ahoy VTuber", "handle": "AhoyVTuber", "role": "fan_page",
                    "verified_title": "Ahoy VTuber Ch.",
                },
                {
                    "name": "Sashimi Clips", "handle": "SashimiClips", "role": "fan_page",
                    "verified_title": "Sashimi Clips",
                },
            ],
            "instagram": [
                {
                    "name": "hololive", "handle": "hololiveproduction_en", "role": "related",
                    "alternate_handles": (
                        "hololiveid_official", "kureijiollie", "robocosan_hololive",
                        "momosuzunene_hololive", "ayunda_risu", "airani_iofifteen",
                        "hololiverecords", "hololive_official",
                    ),
                },
                {"name": "Kureiji Ollie", "handle": "kureijiollie"},
                {"name": "Kobo Kanaeru", "handle": "kobokanaeru"},
                {"name": "Moona Hoshinova", "handle": "moonahoshinova"},
                {"name": "Vestia Zeta", "handle": "vestiazeta"},
                {"name": "Kaela Kovalskia", "handle": "kaelakovalskia"},
                {"name": "Ayunda Risu", "handle": "ayunda_risu"},
                {"name": "Airani Iofifteen", "handle": "airani_iofifteen"},
                {"name": "Pavolia Reine", "handle": "pavoliareine"},
                {"name": "Anya Melfissa", "handle": "anyamelfissa"},
                {"name": "Mori Calliope", "handle": "moricalliope_official"},
                {"name": "Elizabeth Rose Bloodflame", "handle": "lizrose_holoen"},
                {"name": "Nerissa Ravencroft", "handle": "nerissa_ravencroft"},
                {"name": "Raora Panthera", "handle": "raorapanthera_hololiveen"},
                {"name": "Robocosan", "handle": "robocosan_hololive"},
                {"name": "Momosuzu Nene", "handle": "momosuzunene_hololive"},
                {"name": "Hoshimachi Suisei", "handle": "hoshimachisuisei_official"},
                {"name": "Oozora Subaru", "handle": "oozorasubaru"},
                {"name": "hololive Indonesia", "handle": "hololiveid_official"},
                {"name": "hololive Records", "handle": "hololiverecords"},
                {"name": "NIJISANJI EN", "handle": "nijisanji_en"},
            ],
        },
    },
}

_FAN_TOKEN_MIN = 6


def _brand_entry(brand: str) -> dict[str, Any] | None:
    """Find a brand by full id, 8-hex key, or a known name (case-insensitive). Off-limits brands -> None."""
    raw = (brand or "").strip().lower()
    if not raw:
        return None
    if raw in OFF_LIMITS_BRANDS or any(raw == b[:8] for b in OFF_LIMITS_BRANDS):
        return None
    if raw in BRANDS:
        return BRANDS[raw]
    if re.fullmatch(r"[0-9a-f]{32}", raw) and raw[:8] in BRANDS:
        return BRANDS[raw[:8]]
    for entry in BRANDS.values():
        if raw in entry["names"]:
            return entry
    return None


def known_brand(brand: str) -> bool:
    return _brand_entry(brand) is not None


def niche_terms(brand: str, extra_keywords: set[str] | list[str] | None = None) -> set[str]:
    """Words and phrases that mark a clip as niche for ``brand``.

    Known brand: its creators + keywords + ``extra_keywords``, minus the generic gaming words unless the
    brand is a gaming brand (a Fortnite clip is not niche for G2G sports or vtubers: TT-NICHE-1).
    Unknown brand (a new batch brand not yet listed): ``extra_keywords`` as they are.
    """
    extra = {" ".join(str(k).lower().split()) for k in (extra_keywords or []) if str(k).strip()}
    entry = _brand_entry(brand)
    if entry is None:
        return extra
    terms = set(entry["keywords"])
    for c in [entry["main"], *entry["fan_pages"], *entry["related"]]:
        if c.get("name"):
            terms.add(" ".join(c["name"].lower().split()))
        if c.get("handle"):
            terms.add(norm_handle(c["handle"]))
    if entry["gaming"]:
        terms |= extra
    else:
        terms |= extra - set(GAMING_WORDS)
    return {t for t in terms if t}


def _fan_page_hit(text: str, entry: dict[str, Any]) -> bool:
    handles = [norm_handle(c.get("handle") or "") for c in [entry["main"], *entry["fan_pages"]]]
    tokens = [h for h in handles if len(h) >= _FAN_TOKEN_MIN]
    if not tokens:
        return False
    words = re.findall(r"[a-z0-9_.]+", (text or "").lower())
    return any(tok in w.replace("_", "").replace(".", "") for w in words for tok in tokens)


def is_niche(text: str, brand: str, extra_keywords: set[str] | list[str] | None = None) -> bool:
    """True when a clip's caption + creator ``text`` belongs to ``brand``'s niche (empty text -> False)."""
    if not (text or "").strip():
        return False
    entry = _brand_entry(brand)
    if entry is not None and _fan_page_hit(text, entry):
        return True
    terms = niche_terms(brand, extra_keywords)
    return bool(terms) and bool(niche_match(text, terms))


_PLATFORM_ALIASES = {"ig": "instagram", "instagram": "instagram", "tt": "tiktok", "tiktok": "tiktok", "yt": "youtube", "youtube": "youtube"}


def seed_creators(brand: str, *, platform: str = "") -> list[dict[str, Any]]:
    """Seed creators for seed-and-steer search: optional platform seeds, then main, fan pages, and related."""
    entry = _brand_entry(brand)
    if entry is None:
        return []
    out: list[dict[str, Any]] = []
    norm_plat = _PLATFORM_ALIASES.get((platform or "").strip().lower(), "")
    if norm_plat:
        plat_map = entry.get("platform_seeds") or {}
        for c in plat_map.get(norm_plat, ()):
            out.append(
                {
                    "name": str(c.get("name") or ""),
                    "handle": norm_handle(str(c.get("handle") or "")),
                    "role": str(c.get("role") or "related"),
                    "verified_title": str(c.get("verified_title") or ""),
                    "alternate_handles": c.get("alternate_handles", ()),
                    "legacy_alternate_handles": c.get("legacy_alternate_handles"),
                }
            )
    for role, items in (("main", [entry["main"]]), ("fan_page", entry["fan_pages"]), ("related", entry["related"])):
        for c in items:
            out.append({"name": str(c.get("name") or ""), "handle": norm_handle(str(c.get("handle") or "")), "role": role})
    return out


def platform_seed_allowlist(brand: str, platform: str) -> dict[str, dict[str, Any]]:
    """Return the platform's seed identities, indexed by normalized handle."""
    entry = _brand_entry(brand)
    norm_plat = _PLATFORM_ALIASES.get((platform or "").strip().lower(), "")
    if entry is None or not norm_plat:
        return {}

    seeds = entry.get("platform_seeds", {}).get(norm_plat, ())
    allowed: dict[str, dict[str, Any]] = {}
    for seed in seeds:
        raw = seed["handle"]
        allowed[norm_handle(raw)] = {
            "name": seed["name"],
            "handle": raw,
            "verified_title": seed.get("verified_title", ""),
            "role": seed.get("role", "related"),
        }
    for seed in seeds:
        for raw in seed.get("alternate_handles", ()):
            allowed.setdefault(norm_handle(raw), {
                "name": seed["name"],
                "handle": raw,
                "verified_title": "",
                "role": seed.get("role", "related"),
            })
    return allowed

"""Schema-validated per-brand JSON loader and writer (shared across RobotApp and ClipMaker).

Zero external or repo-specific imports: this exact file lives in both
``RobotApp/robotapp/warmup/brand_files.py`` and ``ClipMaker/brand_files.py``,
kept identical by ``tools/sync_brand_files.py``.

Each brand lives in one JSON file at ``presets/brands/<brand_id>.json``. Adding a new brand
needs no Python edit in either repo.

Hard safety invariants enforced on every load and save:
- No secret-like keys (``password``, ``token``, ``secret``, ``cookie``, ``api_key``, ...).
- Off-limits brands (GTA 6 Clips ``a71775cd...``) are always rejected.
- Android ``phone_space_user`` must be one of ``0, 10, 11, 12`` or ``null`` (at most one brand per space).
- Android ``phone_space_user == 0`` (home Wi-Fi) is allowed only for a brand with no ``proxy_id``.
- Samsung devices (``SM_*``, ``192.168.1.67``) are always rejected.
- ``caps.uncapped == true`` is allowed only when ``caps.test_brand == true``.
"""

from __future__ import annotations

from contextlib import contextmanager
import json
import logging
import os
import re
import threading
import time
import unicodedata
import uuid
from pathlib import Path
from typing import Any, Iterator

log = logging.getLogger(__name__)

SCHEMA_VERSION = 1

PLATFORMS: tuple[str, ...] = ("tiktok", "instagram", "youtube")
PLATFORM_ALIASES: dict[str, str] = {
    "tt": "tiktok",
    "tiktok": "tiktok",
    "ig": "instagram",
    "instagram": "instagram",
    "yt": "youtube",
    "youtube": "youtube",
}
DEVICE_MODES: tuple[str, ...] = ("phone", "laptop", "both")
PHONE_SPACE_USERS: tuple[int, ...] = (0, 10, 11, 12)
SIGNIN_ROUTES: tuple[str, ...] = ("gmail", "devloop")
SIGNIN_ROUTE_EMAIL_TYPES: dict[str, dict[str, str]] = {
    "gmail": {
        "tiktok": "google_signin",
        "instagram": "gmail",
        "youtube": "gmail",
    },
    "devloop": {
        "tiktok": "devloop_alias",
        "instagram": "devloop_alias",
        "youtube": "gmail",
    },
}
EMAIL_TYPES: tuple[str, ...] = ("devloop_alias", "gmail", "google_signin")
EMAIL_TYPE_ALIASES: dict[str, str] = {
    "devloop": "devloop_alias",
    "devloop_alias": "devloop_alias",
    "devloop-alias": "devloop_alias",
    "devloop alias": "devloop_alias",
    "gmail": "gmail",
    "google": "google_signin",
    "google_signin": "google_signin",
    "google-signin": "google_signin",
    "google signin": "google_signin",
    "google sign-in": "google_signin",
}
DEFAULT_EMAIL_TYPE: dict[str, str] = {
    "tiktok": "google_signin",
    "instagram": "devloop_alias",
    "youtube": "gmail",
}
BRAND_KINDS: tuple[str, ...] = ("clipping", "niche")
WARMUP_SPEEDS: tuple[str, ...] = ("fast", "standard")
CREATOR_ROLES: tuple[str, ...] = ("main", "fan_page", "related")

G2G_BRAND_ID = "f3a1aa5ae667442fb1f2b799ccad30c7"
OFF_LIMITS_BRANDS: frozenset[str] = frozenset({"a71775cde9e44208b00c71b2be00fdce"})
OFF_LIMITS_NAME_TOKENS: tuple[str, ...] = ("gta6", "gtavi", "grandtheftauto")
FORBIDDEN_PHONE_TOKENS: tuple[str, ...] = (
    "sm_",
    "sm-",
    "sm ",
    "samsung",
    "galaxy",
    "s936b",
    "s918b",
    "rrcy1032y6f",
    "192.168.1.67",
)
_FORBIDDEN_PHONE_COLLAPSED: tuple[str, ...] = (
    "samsung",
    "galaxy",
    "s936b",
    "s918b",
    "rrcy1032y6f",
    "192168167",
)
_SAMSUNG_MODEL_RE = re.compile(r"(?:^|[^a-z0-9])sm[\s_-]*[a-z]\d{3}[a-z0-9]*")
FORBIDDEN_SECRET_KEY_TOKENS: tuple[str, ...] = (
    "password",
    "passwd",
    "pwd",
    "passphrase",
    "secret",
    "token",
    "apikey",
    "privatekey",
    "cookie",
    "sessionid",
    "bearer",
    "oauth",
    "authorization",
    "credential",
    "proxyurl",
    "auth",
)
_SECRET_VALUE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"://[^/\s:@]+:[^/\s@]+@"),
    re.compile(r"\bbearer\s+\S+", re.I),
    re.compile(r"sk-ant-[A-Za-z0-9_-]{8,}", re.I),
    re.compile(r"ghp_[A-Za-z0-9]{10,}"),
    re.compile(r"AIza[A-Za-z0-9_-]{10,}"),
    re.compile(r"(?:password|passwd|api[_-]?key|access[_-]?token)\s*[:=]\s*\S+", re.I),
)
_WINDOWS_RESERVED_NAMES: frozenset[str] = frozenset(
    {"con", "prn", "aux", "nul"}
    | {f"com{i}" for i in range(1, 10)}
    | {f"lpt{i}" for i in range(1, 10)}
)

_HEX32_RE = re.compile(r"^[0-9a-f]{32}$")
_BRAND_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,63}$")
_REGION_RE = re.compile(r"^[A-Z]{2}$")
_LOCALE_RE = re.compile(r"^[a-z]{2,3}(?:-[A-Za-z0-9]{2,8})*$")
_GMAIL_RE = re.compile(r"^[^@\s]+@gmail\.com$")
_DEVLOOP_RE = re.compile(r"^[^@\s]+@devloop\.store$")

_TOP_KEYS = frozenset({
    "schema_version",
    "brand_id",
    "brand_key",
    "name",
    "aliases",
    "kind",
    "owner",
    "notes",
    "niche",
    "platforms",
    "signin",
    "device",
    "proxy_id",
    "locale",
    "caps",
})
_SIGNIN_KEYS = frozenset({"route", "gmail", "tiktok_email", "instagram_email"})
_NICHE_KEYS = frozenset({
    "topic",
    "gaming",
    "keywords",
    "search_queries",
    "anchor_queries",
    "instagram_start_urls",
    "main_creator",
    "fan_pages",
    "related_creators",
    "compound_roots",
    "fan_handle_patterns",
    "cooccur_groups",
    "ocr_confusable_roots",
    "camel_split_allowed_short",
    "platform_seeds",
    "image_check_enabled",
})
_PLATFORM_ENTRY_KEYS = frozenset({"enabled", "handle", "email_type", "package"})
_DEVICE_KEYS = frozenset({
    "mode",
    "phone_space_user",
    "phone_model",
    "chameleon_folder_id",
    "chameleon_profile_ids",
    "chameleon_handles",
})
_LOCALE_KEYS = frozenset({"language", "region", "target_locale", "timezone"})
_CAPS_KEYS = frozenset({
    "test_brand",
    "uncapped",
    "warmup_speed",
    "max_writes_per_session",
    "max_comments_per_session",
    "max_searches_per_day",
    "posting_per_day",
})
_CREATOR_KEYS = frozenset({"name", "handle"})
_IG_URL_KEYS = frozenset({"handle", "url"})
_SEED_KEYS = frozenset({
    "name",
    "handle",
    "role",
    "verified_title",
    "alternate_handles",
    "legacy_alternate_handles",
})


class BrandFileError(ValueError):
    """Raised when a brand JSON file fails schema or safety validation."""


# Directory cache: key = resolved dir string -> (snapshot_signature, {brand_key: brand_doc}, error_messages)
_DIR_CACHE: dict[
    str,
    tuple[tuple[tuple[str, int, int], ...], dict[str, dict[str, Any]], tuple[str, ...]],
] = {}
# Explicitly registered runtime brand files (e.g. from WarmupSpec.brand_file): brand_key -> (path_str, mtime_ns, doc)
_REGISTERED: dict[str, tuple[str, int, dict[str, Any]]] = {}
_SAVE_LOCK = threading.RLock()
_LOCK_DEPTH: dict[tuple[int, str], int] = {}


def clear_cache() -> None:
    """Clear directory load cache (does not clear explicitly registered files)."""
    _DIR_CACHE.clear()


def clear_registered_brand_files() -> None:
    """Clear explicitly registered runtime brand files."""
    _REGISTERED.clear()


def default_brands_dir() -> Path:
    """Return the active ``presets/brands`` directory (honors env overrides)."""
    for env_name in ("BRAND_FILES_DIR", "ROBOTAPP_BRANDS_DIR", "CLIPMAKER_BRANDS_DIR"):
        raw = os.environ.get(env_name, "").strip()
        if raw:
            return Path(raw)
    here = Path(__file__).resolve()
    for parent in here.parents:
        candidate = parent / "presets" / "brands"
        if candidate.is_dir():
            return candidate
    for parent in here.parents:
        if (parent / "presets").is_dir() or (parent / ".git").exists():
            return parent / "presets" / "brands"
    return here.parent / "presets" / "brands"


def normalize_platform(platform: str) -> str:
    """Map ``tt``/``ig``/``yt`` or full platform names to canonical lowercase platform."""
    return PLATFORM_ALIASES.get((platform or "").strip().lower(), "")


def normalize_email_type(value: str, platform: str = "") -> str:
    """Normalize an email type alias to ``devloop_alias`` | ``gmail`` | ``google_signin``."""
    raw = (value or "").strip().lower()
    if not raw:
        plat = normalize_platform(platform)
        return DEFAULT_EMAIL_TYPE.get(plat, "gmail")
    mapped = EMAIL_TYPE_ALIASES.get(raw)
    if not mapped:
        raise BrandFileError(f"email_type: invalid value {value!r}; expected one of {EMAIL_TYPES}")
    return mapped


def email_types_for_route(route: str) -> dict[str, str]:
    """Return the per-platform ``email_type`` map for ``signin.route`` (``gmail`` | ``devloop``)."""
    clean = (route or "").strip().lower()
    if clean not in SIGNIN_ROUTE_EMAIL_TYPES:
        raise BrandFileError(f"signin.route: expected one of {SIGNIN_ROUTES}, got {route!r}")
    return dict(SIGNIN_ROUTE_EMAIL_TYPES[clean])


def _strip_invisible(text: str) -> str:
    """NFKC-normalize and strip invisible format/control characters (Cf/Cc, incl. zero-width & bidi)."""
    norm = unicodedata.normalize("NFKC", text or "")
    return "".join(ch for ch in norm if unicodedata.category(ch) not in ("Cf", "Cc"))


def is_valid_brand_id(brand_id: str) -> bool:
    """True when ``brand_id`` matches safe filename rules and is not ``schema`` or a Windows reserved device name."""
    clean = (brand_id or "").strip().lower()
    if not _BRAND_ID_RE.fullmatch(clean):
        return False
    if clean == "schema" or clean in _WINDOWS_RESERVED_NAMES:
        return False
    return True


def is_off_limits_ref(brand_ref: str) -> bool:
    """True when ``brand_ref`` identifies an off-limits brand (e.g. GTA 6 Clips)."""
    raw = _strip_invisible(brand_ref or "").strip().lower()
    if not raw:
        return False
    collapsed = re.sub(r"[^a-z0-9]+", "", raw)
    if not collapsed:
        return False
    for off in OFF_LIMITS_BRANDS:
        prefix8 = off[:8]
        if collapsed == off or prefix8 in collapsed:
            return True
        if len(collapsed) >= 8 and off.startswith(collapsed):
            return True
    return any(tok in collapsed for tok in OFF_LIMITS_NAME_TOKENS)


def _is_forbidden_phone_model(model: str) -> bool:
    raw = _strip_invisible(model or "").strip().lower()
    if not raw:
        return False
    if any(tok in raw for tok in FORBIDDEN_PHONE_TOKENS):
        return True
    if _SAMSUNG_MODEL_RE.search(raw):
        return True
    collapsed = re.sub(r"[^a-z0-9]+", "", raw)
    return any(tok in collapsed for tok in _FORBIDDEN_PHONE_COLLAPSED)


def brand_key_for(brand_id: str) -> str:
    """Return the canonical map key (8-hex prefix for 32-hex IDs, else full slug)."""
    clean = (brand_id or "").strip().lower()
    if _HEX32_RE.fullmatch(clean):
        return clean[:8]
    return clean


def _normalize_secret_key(key: Any) -> str:
    cleaned = _strip_invisible(str(key))
    return re.sub(r"[\s_\-.]+", "", cleaned).lower()


def _check_no_secrets(obj: Any, path: str = "") -> None:
    if isinstance(obj, dict):
        for k, v in obj.items():
            knorm = _normalize_secret_key(k)
            here = f"{path}.{k}" if path else str(k)
            if any(tok in knorm for tok in FORBIDDEN_SECRET_KEY_TOKENS):
                raise BrandFileError(f"{here}: forbidden secret-like key in brand file")
            _check_no_secrets(v, here)
    elif isinstance(obj, list):
        for idx, item in enumerate(obj):
            _check_no_secrets(item, f"{path}[{idx}]")
    elif isinstance(obj, str):
        cleaned = _strip_invisible(obj)
        for candidate in (obj, cleaned):
            for pat in _SECRET_VALUE_PATTERNS:
                if pat.search(candidate):
                    where = path or "root"
                    raise BrandFileError(f"{where}: forbidden secret-like value in brand file")


def _require_dict(value: Any, path: str, allowed_keys: frozenset[str]) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise BrandFileError(f"{path}: expected object")
    extra = sorted(set(value.keys()) - allowed_keys)
    if extra:
        raise BrandFileError(f"{path}: unexpected keys {extra}")
    return value


def _req_str(value: Any, path: str, *, allow_empty: bool = False) -> str:
    if not isinstance(value, str):
        raise BrandFileError(f"{path}: expected string")
    s = value.strip()
    if not allow_empty and not s:
        raise BrandFileError(f"{path}: must be non-empty string")
    return s


def _opt_str(value: Any, path: str, default: str = "") -> str:
    if value is None:
        return default
    if not isinstance(value, str):
        raise BrandFileError(f"{path}: expected string")
    return value.strip()


def _req_bool(value: Any, path: str, default: bool | None = None) -> bool:
    if value is None and default is not None:
        return default
    if not isinstance(value, bool):
        raise BrandFileError(f"{path}: expected boolean")
    return value


def _opt_pos_int(value: Any, path: str, *, allow_zero: bool = False) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise BrandFileError(f"{path}: expected integer or null")
    minimum = 0 if allow_zero else 1
    if value < minimum:
        raise BrandFileError(f"{path}: must be >= {minimum}")
    return value


def _str_list(value: Any, path: str, *, lower: bool = False, unique: bool = False) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list):
        raise BrandFileError(f"{path}: expected list of strings")
    out: list[str] = []
    seen: set[str] = set()
    for idx, item in enumerate(value):
        if not isinstance(item, str):
            raise BrandFileError(f"{path}[{idx}]: expected string")
        clean = item.strip()
        if lower:
            clean = clean.lower()
        if not clean:
            continue
        if unique:
            key = clean.lower()
            if key in seen:
                continue
            seen.add(key)
        out.append(clean)
    return out


def _validate_creator(value: Any, path: str) -> dict[str, str]:
    d = _require_dict(value, path, _CREATOR_KEYS)
    return {
        "name": _opt_str(d.get("name"), f"{path}.name"),
        "handle": _opt_str(d.get("handle"), f"{path}.handle"),
    }


def _validate_seed(value: Any, path: str) -> dict[str, Any]:
    d = _require_dict(value, path, _SEED_KEYS)
    name = _req_str(d.get("name"), f"{path}.name")
    handle = _req_str(d.get("handle"), f"{path}.handle")
    out: dict[str, Any] = {"name": name, "handle": handle}
    if d.get("role") is not None:
        role = _req_str(d["role"], f"{path}.role")
        if role not in CREATOR_ROLES:
            raise BrandFileError(f"{path}.role: expected one of {CREATOR_ROLES}")
        out["role"] = role
    if d.get("verified_title") is not None:
        vt = _opt_str(d["verified_title"], f"{path}.verified_title")
        if vt:
            out["verified_title"] = vt
    if d.get("alternate_handles") is not None:
        alts = _str_list(d["alternate_handles"], f"{path}.alternate_handles")
        if alts:
            out["alternate_handles"] = alts
    if d.get("legacy_alternate_handles") is not None:
        leg = _str_list(d["legacy_alternate_handles"], f"{path}.legacy_alternate_handles")
        if leg:
            out["legacy_alternate_handles"] = leg
    return out


def _opt_email(value: Any, path: str, pattern: re.Pattern[str], domain_label: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise BrandFileError(f"{path}: expected string or null")
    clean = value.strip().lower()
    if not clean:
        return None
    if not pattern.fullmatch(clean):
        raise BrandFileError(f"{path}: must be a {domain_label} address, got {value!r}")
    return clean


def _validate_signin(value: Any, platforms_out: dict[str, dict[str, Any]]) -> dict[str, Any] | None:
    if value is None:
        return None
    d = _require_dict(value, "signin", _SIGNIN_KEYS)
    route = _req_str(d.get("route"), "signin.route").lower()
    if route not in SIGNIN_ROUTES:
        raise BrandFileError(f"signin.route: expected one of {SIGNIN_ROUTES}, got {route!r}")

    if route == "gmail":
        gmail = _opt_email(d.get("gmail"), "signin.gmail", _GMAIL_RE, "@gmail.com")
        if gmail is None:
            raise BrandFileError("signin.gmail: required @gmail.com address when signin.route='gmail'")
        raw_tt = d.get("tiktok_email")
        if raw_tt is not None and (not isinstance(raw_tt, str) or raw_tt.strip()):
            raise BrandFileError("signin.tiktok_email: must be null when signin.route='gmail'")
        raw_ig = d.get("instagram_email")
        if raw_ig is not None and (not isinstance(raw_ig, str) or raw_ig.strip()):
            raise BrandFileError("signin.instagram_email: must be null when signin.route='gmail'")
        tiktok_email: str | None = None
        instagram_email: str | None = None
    else:
        gmail = _opt_email(d.get("gmail"), "signin.gmail", _GMAIL_RE, "@gmail.com")
        tiktok_email = _opt_email(d.get("tiktok_email"), "signin.tiktok_email", _DEVLOOP_RE, "@devloop.store")
        instagram_email = _opt_email(
            d.get("instagram_email"), "signin.instagram_email", _DEVLOOP_RE, "@devloop.store"
        )
        if (platforms_out.get("youtube") or {}).get("enabled") and gmail is None:
            raise BrandFileError("signin.gmail: required @gmail.com address for YouTube when signin.route='devloop'")
        if (platforms_out.get("tiktok") or {}).get("enabled") and tiktok_email is None:
            raise BrandFileError(
                "signin.tiktok_email: required @devloop.store address for TikTok when signin.route='devloop'"
            )
        if (platforms_out.get("instagram") or {}).get("enabled") and instagram_email is None:
            raise BrandFileError(
                "signin.instagram_email: required @devloop.store address for Instagram when signin.route='devloop'"
            )

    expected_types = SIGNIN_ROUTE_EMAIL_TYPES[route]
    for plat, cfg in platforms_out.items():
        want_et = expected_types[plat]
        if cfg["email_type"] != want_et:
            raise BrandFileError(
                f"platforms.{plat}.email_type: must be {want_et!r} when signin.route={route!r}, "
                f"got {cfg['email_type']!r}"
            )

    return {
        "route": route,
        "gmail": gmail,
        "tiktok_email": tiktok_email,
        "instagram_email": instagram_email,
    }


def validate_brand_data(data: dict[str, Any], *, expected_id: str = "") -> dict[str, Any]:
    """Validate and normalize one brand JSON object. Raises ``BrandFileError`` on any problem."""
    if not isinstance(data, dict):
        raise BrandFileError("root: expected JSON object")
    _check_no_secrets(data)
    _require_dict(data, "root", _TOP_KEYS)

    version = data.get("schema_version")
    if isinstance(version, bool) or version != SCHEMA_VERSION:
        raise BrandFileError(f"schema_version: expected {SCHEMA_VERSION}, got {version!r}")

    brand_id = _req_str(data.get("brand_id"), "brand_id").lower()
    if not is_valid_brand_id(brand_id):
        raise BrandFileError(f"brand_id: invalid or reserved id {brand_id!r}")
    if expected_id and brand_id != expected_id.strip().lower():
        raise BrandFileError(f"brand_id: {brand_id!r} does not match filename stem {expected_id!r}")
    if is_off_limits_ref(brand_id):
        raise BrandFileError(f"brand_id: {brand_id!r} is off-limits")

    derived_key = brand_key_for(brand_id)
    raw_key = _opt_str(data.get("brand_key"), "brand_key", default=derived_key).lower()
    if raw_key != derived_key:
        raise BrandFileError(f"brand_key: {raw_key!r} must equal {derived_key!r}")

    name = _req_str(data.get("name"), "name")
    if is_off_limits_ref(name):
        raise BrandFileError(f"name: {name!r} is off-limits")

    aliases = _str_list(data.get("aliases"), "aliases", lower=True, unique=True)
    if name.lower() not in aliases:
        aliases.insert(0, name.lower())
    for alias in aliases:
        if is_off_limits_ref(alias):
            raise BrandFileError(f"aliases: {alias!r} is off-limits")

    kind = _opt_str(data.get("kind"), "kind", default="niche").lower()
    if kind not in BRAND_KINDS:
        raise BrandFileError(f"kind: expected one of {BRAND_KINDS}, got {kind!r}")

    owner = _opt_str(data.get("owner"), "owner")
    notes = _opt_str(data.get("notes"), "notes")

    # --- niche ---
    niche_in = _require_dict(data.get("niche"), "niche", _NICHE_KEYS)
    topic = _opt_str(niche_in.get("topic"), "niche.topic", default=name)
    if is_off_limits_ref(topic):
        raise BrandFileError(f"niche.topic: {topic!r} is off-limits")
    gaming = _req_bool(niche_in.get("gaming"), "niche.gaming", default=False)
    keywords = _str_list(niche_in.get("keywords"), "niche.keywords")
    for idx, kw in enumerate(keywords):
        if is_off_limits_ref(kw):
            raise BrandFileError(f"niche.keywords[{idx}]: {kw!r} is off-limits")
    search_queries = _str_list(niche_in.get("search_queries"), "niche.search_queries")
    for idx, q in enumerate(search_queries):
        if is_off_limits_ref(q):
            raise BrandFileError(f"niche.search_queries[{idx}]: {q!r} is off-limits")
    anchor_queries = _str_list(niche_in.get("anchor_queries"), "niche.anchor_queries")
    for idx, q in enumerate(anchor_queries):
        if is_off_limits_ref(q):
            raise BrandFileError(f"niche.anchor_queries[{idx}]: {q!r} is off-limits")

    raw_ig_urls = niche_in.get("instagram_start_urls")
    ig_urls: list[dict[str, str]] = []
    if raw_ig_urls is not None:
        if not isinstance(raw_ig_urls, list):
            raise BrandFileError("niche.instagram_start_urls: expected list")
        for idx, item in enumerate(raw_ig_urls):
            entry = _require_dict(item, f"niche.instagram_start_urls[{idx}]", _IG_URL_KEYS)
            ig_urls.append({
                "handle": _opt_str(entry.get("handle"), f"niche.instagram_start_urls[{idx}].handle"),
                "url": _req_str(entry.get("url"), f"niche.instagram_start_urls[{idx}].url"),
            })

    main_creator = (
        _validate_creator(niche_in["main_creator"], "niche.main_creator")
        if niche_in.get("main_creator") is not None
        else {"name": "", "handle": ""}
    )
    if is_off_limits_ref(main_creator["name"]) or is_off_limits_ref(main_creator["handle"]):
        raise BrandFileError(f"niche.main_creator: {main_creator!r} is off-limits")
    raw_fan_pages = niche_in.get("fan_pages")
    if raw_fan_pages is None:
        fan_pages: list[dict[str, str]] = []
    elif isinstance(raw_fan_pages, list):
        fan_pages = [_validate_creator(c, f"niche.fan_pages[{i}]") for i, c in enumerate(raw_fan_pages)]
    else:
        raise BrandFileError("niche.fan_pages: expected list")
    for i, c in enumerate(fan_pages):
        if is_off_limits_ref(c["name"]) or is_off_limits_ref(c["handle"]):
            raise BrandFileError(f"niche.fan_pages[{i}]: {c!r} is off-limits")

    raw_related = niche_in.get("related_creators")
    if raw_related is None:
        related_creators: list[dict[str, str]] = []
    elif isinstance(raw_related, list):
        related_creators = [_validate_creator(c, f"niche.related_creators[{i}]") for i, c in enumerate(raw_related)]
    else:
        raise BrandFileError("niche.related_creators: expected list")
    for i, c in enumerate(related_creators):
        if is_off_limits_ref(c["name"]) or is_off_limits_ref(c["handle"]):
            raise BrandFileError(f"niche.related_creators[{i}]: {c!r} is off-limits")

    compound_roots = _str_list(niche_in.get("compound_roots"), "niche.compound_roots", lower=True)
    fan_handle_patterns = _str_list(niche_in.get("fan_handle_patterns"), "niche.fan_handle_patterns")
    for idx, pat in enumerate(fan_handle_patterns):
        try:
            re.compile(pat, re.I)
        except re.error as exc:
            raise BrandFileError(f"niche.fan_handle_patterns[{idx}]: invalid regex: {exc}") from exc

    raw_cooccur = niche_in.get("cooccur_groups")
    cooccur_groups: list[list[str]] = []
    if raw_cooccur is not None:
        if not isinstance(raw_cooccur, list):
            raise BrandFileError("niche.cooccur_groups: expected list of lists")
        for idx, grp in enumerate(raw_cooccur):
            vals = _str_list(grp, f"niche.cooccur_groups[{idx}]", lower=True)
            if vals:
                cooccur_groups.append(vals)

    ocr_confusable_roots = _str_list(niche_in.get("ocr_confusable_roots"), "niche.ocr_confusable_roots", lower=True)
    camel_split_allowed_short = _str_list(
        niche_in.get("camel_split_allowed_short"), "niche.camel_split_allowed_short", lower=True
    )

    raw_pseeds = niche_in.get("platform_seeds")
    platform_seeds: dict[str, list[dict[str, Any]]] = {}
    if raw_pseeds is not None:
        if not isinstance(raw_pseeds, dict):
            raise BrandFileError("niche.platform_seeds: expected object")
        for pkey, items in raw_pseeds.items():
            norm_p = normalize_platform(str(pkey))
            if not norm_p:
                raise BrandFileError(f"niche.platform_seeds.{pkey}: unknown platform")
            if not isinstance(items, list):
                raise BrandFileError(f"niche.platform_seeds.{pkey}: expected list")
            platform_seeds[norm_p] = [
                _validate_seed(s, f"niche.platform_seeds.{norm_p}[{i}]") for i, s in enumerate(items)
            ]

    image_check_enabled = _req_bool(niche_in.get("image_check_enabled"), "niche.image_check_enabled", default=False)

    niche_out: dict[str, Any] = {
        "topic": topic,
        "gaming": gaming,
        "keywords": keywords,
        "search_queries": search_queries,
        "anchor_queries": anchor_queries,
        "instagram_start_urls": ig_urls,
        "main_creator": main_creator,
        "fan_pages": fan_pages,
        "related_creators": related_creators,
        "compound_roots": compound_roots,
        "fan_handle_patterns": fan_handle_patterns,
        "cooccur_groups": cooccur_groups,
        "ocr_confusable_roots": ocr_confusable_roots,
        "camel_split_allowed_short": camel_split_allowed_short,
        "platform_seeds": platform_seeds,
        "image_check_enabled": image_check_enabled,
    }

    # --- platforms ---
    plats_in = _require_dict(data.get("platforms"), "platforms", frozenset(PLATFORMS))
    if not plats_in:
        raise BrandFileError("platforms: must specify at least one platform")
    platforms_out: dict[str, dict[str, Any]] = {}
    enabled_count = 0
    for plat in PLATFORMS:
        if plat not in plats_in:
            continue
        pentry = _require_dict(plats_in[plat], f"platforms.{plat}", _PLATFORM_ENTRY_KEYS)
        enabled = _req_bool(pentry.get("enabled"), f"platforms.{plat}.enabled", default=True)
        if enabled:
            enabled_count += 1
        handle = _opt_str(pentry.get("handle"), f"platforms.{plat}.handle").lstrip("@")
        raw_etype = _opt_str(pentry.get("email_type"), f"platforms.{plat}.email_type")
        if raw_etype not in EMAIL_TYPES:
            raise BrandFileError(
                f"platforms.{plat}.email_type: expected one of {EMAIL_TYPES}, got {raw_etype!r}"
            )
        entry_out: dict[str, Any] = {
            "enabled": enabled,
            "handle": handle,
            "email_type": raw_etype,
        }
        pkg = _opt_str(pentry.get("package"), f"platforms.{plat}.package")
        if pkg:
            entry_out["package"] = pkg
        platforms_out[plat] = entry_out
    if enabled_count == 0:
        raise BrandFileError("platforms: at least one platform must have enabled=true")

    # --- signin (optional) ---
    signin_out = _validate_signin(data.get("signin"), platforms_out)

    # --- proxy_id ---
    proxy_id = _opt_str(data.get("proxy_id"), "proxy_id")

    # --- device ---
    dev_in = _require_dict(data.get("device"), "device", _DEVICE_KEYS)
    mode = _req_str(dev_in.get("mode"), "device.mode").lower()
    if mode not in DEVICE_MODES:
        raise BrandFileError(f"device.mode: expected one of {DEVICE_MODES}, got {mode!r}")

    phone_model = _opt_str(dev_in.get("phone_model"), "device.phone_model")
    if _is_forbidden_phone_model(phone_model):
        raise BrandFileError(f"device.phone_model: forbidden device {phone_model!r}")

    phone_user = _opt_pos_int(dev_in.get("phone_space_user"), "device.phone_space_user", allow_zero=True)
    if mode == "laptop" and phone_user is not None:
        raise BrandFileError("device.phone_space_user: must be null when device.mode='laptop'")
    if phone_user is not None and phone_user not in PHONE_SPACE_USERS:
        raise BrandFileError(
            f"device.phone_space_user: expected one of {PHONE_SPACE_USERS} or null, got {phone_user!r}"
        )
    if phone_user == 0 and proxy_id:
        raise BrandFileError(
            "device.phone_space_user: Android User 0 (home Wi-Fi) is only allowed for a brand with no proxy_id"
        )

    folder_id = _opt_str(dev_in.get("chameleon_folder_id"), "device.chameleon_folder_id")
    raw_pids = dev_in.get("chameleon_profile_ids")
    chameleon_profile_ids: dict[str, str] = {}
    if raw_pids is not None:
        if not isinstance(raw_pids, dict):
            raise BrandFileError("device.chameleon_profile_ids: expected object")
        for pkey, pid in raw_pids.items():
            norm_p = normalize_platform(str(pkey))
            if not norm_p:
                raise BrandFileError(f"device.chameleon_profile_ids.{pkey}: unknown platform")
            pid_s = _opt_str(pid, f"device.chameleon_profile_ids.{norm_p}")
            if pid_s:
                chameleon_profile_ids[norm_p] = pid_s

    raw_chandles = dev_in.get("chameleon_handles")
    chameleon_handles: dict[str, str] = {}
    if raw_chandles is not None:
        if not isinstance(raw_chandles, dict):
            raise BrandFileError("device.chameleon_handles: expected object")
        parsed_chandles: dict[str, str] = {}
        for pkey, raw_h in raw_chandles.items():
            norm_p = normalize_platform(str(pkey))
            if not norm_p:
                raise BrandFileError(f"device.chameleon_handles.{pkey}: unknown platform")
            h_s = _opt_str(raw_h, f"device.chameleon_handles.{norm_p}").lstrip("@")
            if is_off_limits_ref(h_s):
                raise BrandFileError(f"device.chameleon_handles.{norm_p}: {h_s!r} is off-limits")
            if h_s:
                parsed_chandles[norm_p] = h_s
        for plat in PLATFORMS:
            if plat in parsed_chandles:
                chameleon_handles[plat] = parsed_chandles[plat]

    device_out: dict[str, Any] = {
        "mode": mode,
        "phone_space_user": phone_user,
        "phone_model": phone_model,
        "chameleon_folder_id": folder_id,
        "chameleon_profile_ids": chameleon_profile_ids,
    }
    if chameleon_handles:
        device_out["chameleon_handles"] = chameleon_handles

    # --- locale ---
    loc_in = _require_dict(data.get("locale"), "locale", _LOCALE_KEYS)
    language = _req_str(loc_in.get("language"), "locale.language")
    region = _req_str(loc_in.get("region"), "locale.region").upper()
    if not _REGION_RE.fullmatch(region):
        raise BrandFileError(f"locale.region: expected 2-letter ISO code, got {region!r}")
    target_locale = _req_str(loc_in.get("target_locale"), "locale.target_locale")
    if not _LOCALE_RE.fullmatch(target_locale):
        raise BrandFileError(f"locale.target_locale: invalid locale tag {target_locale!r}")
    timezone = _req_str(loc_in.get("timezone"), "locale.timezone")
    if "/" not in timezone and timezone != "UTC":
        raise BrandFileError(f"locale.timezone: expected IANA timezone like 'America/New_York', got {timezone!r}")
    locale_out = {
        "language": language,
        "region": region,
        "target_locale": target_locale,
        "timezone": timezone,
    }

    # --- caps ---
    caps_in = _require_dict(data.get("caps"), "caps", _CAPS_KEYS)
    test_brand = _req_bool(caps_in.get("test_brand"), "caps.test_brand", default=False)
    uncapped = _req_bool(caps_in.get("uncapped"), "caps.uncapped", default=False)
    if uncapped and not test_brand:
        raise BrandFileError("caps.uncapped: uncapped=true requires caps.test_brand=true")
    warmup_speed = _opt_str(caps_in.get("warmup_speed"), "caps.warmup_speed", default="fast").lower()
    if warmup_speed not in WARMUP_SPEEDS:
        raise BrandFileError(f"caps.warmup_speed: expected one of {WARMUP_SPEEDS}, got {warmup_speed!r}")
    caps_out = {
        "test_brand": test_brand,
        "uncapped": uncapped,
        "warmup_speed": warmup_speed,
        "max_writes_per_session": _opt_pos_int(
            caps_in.get("max_writes_per_session"), "caps.max_writes_per_session"
        ),
        "max_comments_per_session": _opt_pos_int(
            caps_in.get("max_comments_per_session"), "caps.max_comments_per_session", allow_zero=True
        ),
        "max_searches_per_day": _opt_pos_int(
            caps_in.get("max_searches_per_day"), "caps.max_searches_per_day", allow_zero=True
        ),
        "posting_per_day": _opt_pos_int(
            caps_in.get("posting_per_day"), "caps.posting_per_day", allow_zero=True
        ),
    }

    out_doc: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "brand_id": brand_id,
        "brand_key": derived_key,
        "name": name,
        "aliases": aliases,
        "kind": kind,
        "owner": owner,
        "notes": notes,
        "niche": niche_out,
        "platforms": platforms_out,
    }
    if signin_out is not None:
        out_doc["signin"] = signin_out
    out_doc.update({
        "device": device_out,
        "proxy_id": proxy_id,
        "locale": locale_out,
        "caps": caps_out,
    })
    return out_doc


def load_brand_file(path: Path | str) -> dict[str, Any]:
    """Read and validate one brand JSON file from disk."""
    p = Path(path)
    stem = p.stem.strip().lower()
    if stem.split(".", 1)[0] in _WINDOWS_RESERVED_NAMES or not is_valid_brand_id(stem):
        raise BrandFileError(f"{p}: invalid or reserved brand filename {p.name!r}")
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise BrandFileError(f"{p}: failed to read JSON: {exc}") from exc
    return validate_brand_data(raw, expected_id=p.stem)


def register_brand_file(path: Path | str) -> dict[str, Any]:
    """Validate and register an external brand JSON file for the current process."""
    p = Path(path).resolve()
    mtime_ns = p.stat().st_mtime_ns
    doc = load_brand_file(p)
    _REGISTERED[doc["brand_key"]] = (str(p), mtime_ns, doc)
    return doc


def _dir_snapshot(directory: Path) -> tuple[tuple[str, int, int], ...]:
    if not directory.is_dir():
        return ()
    entries: list[tuple[str, int, int]] = []
    for p in sorted(directory.glob("*.json")):
        if p.name == "schema.json" or p.name.startswith((".", "_")):
            continue
        try:
            st = p.stat()
        except OSError:
            continue
        entries.append((p.name, st.st_mtime_ns, st.st_size))
    return tuple(entries)


def load_brands(
    brands_dir: Path | str | None = None,
    *,
    strict: bool = False,
) -> dict[str, dict[str, Any]]:
    """Load all validated brand files in ``brands_dir`` (mtime-cached) plus registered files.

    Keyed by ``brand_key`` (first 8 hex chars for 32-hex IDs, else full slug).
    When ``strict=False`` (default), corrupt/invalid files are logged and skipped (fail-closed per brand)
    so healthy brands continue to load. When ``strict=True``, any invalid or duplicate file raises
    ``BrandFileError``.
    """
    directory = Path(brands_dir).resolve() if brands_dir is not None else default_brands_dir().resolve()
    key = str(directory)
    snap = _dir_snapshot(directory)
    cached = _DIR_CACHE.get(key)
    if cached is not None and cached[0] == snap:
        if strict and cached[2]:
            raise BrandFileError(cached[2][0])
        loaded = dict(cached[1])
    else:
        loaded = {}
        seen_ids: set[str] = set()
        seen_spaces: dict[int, str] = {}
        errors: list[str] = []
        for name, _mtime, _size in snap:
            path = directory / name
            try:
                doc = load_brand_file(path)
            except BrandFileError as exc:
                if strict:
                    raise
                log.warning("Skipping invalid brand file %s: %s", path, exc)
                errors.append(str(exc))
                continue
            if doc["brand_id"] in seen_ids:
                msg = f"{path}: duplicate brand_id {doc['brand_id']!r}"
                if strict:
                    raise BrandFileError(msg)
                log.warning("Skipping duplicate brand file %s: %s", path, msg)
                errors.append(msg)
                continue
            if doc["brand_key"] in loaded:
                msg = f"{path}: duplicate brand_key {doc['brand_key']!r}"
                if strict:
                    raise BrandFileError(msg)
                log.warning("Skipping duplicate brand file %s: %s", path, msg)
                errors.append(msg)
                continue
            space_user = doc["device"].get("phone_space_user")
            if space_user is not None:
                if space_user in seen_spaces:
                    msg = (
                        f"{path}: duplicate device.phone_space_user {space_user} "
                        f"(already assigned to {seen_spaces[space_user]!r})"
                    )
                    if strict:
                        raise BrandFileError(msg)
                    log.warning("Skipping duplicate phone_space_user brand file %s: %s", path, msg)
                    errors.append(msg)
                    continue
                seen_spaces[space_user] = doc["brand_id"]
            seen_ids.add(doc["brand_id"])
            loaded[doc["brand_key"]] = doc
        _DIR_CACHE[key] = (snap, dict(loaded), tuple(errors))

    if brands_dir is None and _REGISTERED:
        for bkey, (rpath, rmtime, rdoc) in list(_REGISTERED.items()):
            p = Path(rpath)
            if p.is_file():
                try:
                    cur_mtime = p.stat().st_mtime_ns
                    if cur_mtime != rmtime:
                        rdoc = load_brand_file(p)
                        _REGISTERED[bkey] = (rpath, cur_mtime, rdoc)
                except (OSError, BrandFileError):
                    pass
            loaded[bkey] = rdoc
    return loaded


def list_brands(brands_dir: Path | str | None = None, *, strict: bool = False) -> list[dict[str, Any]]:
    """Return all loaded brand documents sorted by ``name`` then ``brand_id``."""
    return sorted(
        load_brands(brands_dir, strict=strict).values(),
        key=lambda d: (d["name"].lower(), d["brand_id"]),
    )


def find_brand(brand_ref: str, *, brands_dir: Path | str | None = None) -> dict[str, Any] | None:
    """Find a brand doc by full id, 8-hex key, name, or alias (case-insensitive). Off-limits -> None."""
    raw = (brand_ref or "").strip().lower()
    if not raw or is_off_limits_ref(raw):
        return None
    brands = load_brands(brands_dir)
    if raw in brands:
        return brands[raw]
    if _HEX32_RE.fullmatch(raw) and raw[:8] in brands:
        doc = brands[raw[:8]]
        if doc["brand_id"] == raw:
            return doc
    for doc in brands.values():
        if raw == doc["brand_id"] or raw == doc["name"].lower() or raw in doc["aliases"]:
            return doc
    return None


def to_creator_entry(brand: dict[str, Any]) -> dict[str, Any]:
    """Convert a validated brand file into the exact ``creators.py`` entry dict shape."""
    niche = brand["niche"]
    entry: dict[str, Any] = {
        "names": tuple(brand["aliases"]),
        "main": dict(niche["main_creator"]),
        "fan_pages": [dict(c) for c in niche["fan_pages"]],
        "related": [dict(c) for c in niche["related_creators"]],
        "keywords": tuple(niche["keywords"]),
        "gaming": bool(niche["gaming"]),
    }
    if niche["compound_roots"]:
        entry["compound_roots"] = tuple(niche["compound_roots"])
    if niche["fan_handle_patterns"]:
        entry["fan_handle_patterns"] = tuple(niche["fan_handle_patterns"])
    if niche["cooccur_groups"]:
        entry["cooccur_groups"] = tuple(tuple(g) for g in niche["cooccur_groups"])
    if niche["ocr_confusable_roots"]:
        entry["ocr_confusable_roots"] = tuple(niche["ocr_confusable_roots"])
    if niche["camel_split_allowed_short"]:
        entry["camel_split_allowed_short"] = frozenset(niche["camel_split_allowed_short"])
    if niche["platform_seeds"]:
        pseeds: dict[str, list[dict[str, Any]]] = {}
        for plat, items in niche["platform_seeds"].items():
            plat_list: list[dict[str, Any]] = []
            for seed in items:
                s: dict[str, Any] = {"name": seed["name"], "handle": seed["handle"]}
                if seed.get("role"):
                    s["role"] = seed["role"]
                if seed.get("verified_title"):
                    s["verified_title"] = seed["verified_title"]
                if seed.get("alternate_handles"):
                    s["alternate_handles"] = tuple(seed["alternate_handles"])
                if seed.get("legacy_alternate_handles"):
                    s["legacy_alternate_handles"] = tuple(seed["legacy_alternate_handles"])
                plat_list.append(s)
            pseeds[plat] = plat_list
        entry["platform_seeds"] = pseeds
    return entry


def load_creator_entries(brands_dir: Path | str | None = None) -> dict[str, dict[str, Any]]:
    """Return ``{brand_key: creator_entry}`` for all brand files."""
    return {k: to_creator_entry(doc) for k, doc in load_brands(brands_dir).items()}


def find_creator_entry(brand_ref: str, *, brands_dir: Path | str | None = None) -> dict[str, Any] | None:
    """Return the ``creators.py``-shaped dict for ``brand_ref``, else None."""
    doc = find_brand(brand_ref, brands_dir=brands_dir)
    return to_creator_entry(doc) if doc is not None else None


def is_uncapped_test_brand(brand_ref: str, *, brands_dir: Path | str | None = None) -> bool:
    """True only when a brand file explicitly marks ``caps.test_brand=true`` and ``caps.uncapped=true``."""
    doc = find_brand(brand_ref, brands_dir=brands_dir)
    if doc is None:
        return False
    caps = doc.get("caps") or {}
    return bool(caps.get("test_brand")) and bool(caps.get("uncapped"))


def brand_caps(brand_ref: str, *, brands_dir: Path | str | None = None) -> dict[str, Any]:
    """Return the validated ``caps`` block for ``brand_ref`` (safe capped defaults if unknown)."""
    doc = find_brand(brand_ref, brands_dir=brands_dir)
    if doc is not None:
        return dict(doc["caps"])
    return {
        "test_brand": False,
        "uncapped": False,
        "warmup_speed": "fast",
        "max_writes_per_session": None,
        "max_comments_per_session": None,
        "max_searches_per_day": None,
        "posting_per_day": None,
    }


def brand_search_queries(brand_ref: str, *, brands_dir: Path | str | None = None) -> list[str]:
    """Return the brand file's ``niche.search_queries`` (or ``[]`` if unknown)."""
    doc = find_brand(brand_ref, brands_dir=brands_dir)
    return list(doc["niche"]["search_queries"]) if doc is not None else []


def brand_device(brand_ref: str, *, brands_dir: Path | str | None = None) -> dict[str, Any] | None:
    """Return the brand file's ``device`` dict (or ``None`` if unknown)."""
    doc = find_brand(brand_ref, brands_dir=brands_dir)
    return dict(doc["device"]) if doc is not None else None


def brand_locale(brand_ref: str, *, brands_dir: Path | str | None = None) -> dict[str, Any] | None:
    """Return the brand file's ``locale`` dict (or ``None`` if unknown)."""
    doc = find_brand(brand_ref, brands_dir=brands_dir)
    return dict(doc["locale"]) if doc is not None else None


def brand_email_type(brand_ref: str, platform: str, *, brands_dir: Path | str | None = None) -> str:
    """Return ``devloop_alias`` | ``gmail`` | ``google_signin`` for ``(brand_ref, platform)``."""
    norm_p = normalize_platform(platform)
    doc = find_brand(brand_ref, brands_dir=brands_dir)
    if doc is not None and norm_p in doc["platforms"]:
        return str(doc["platforms"][norm_p]["email_type"])
    return DEFAULT_EMAIL_TYPE.get(norm_p, "")


def brand_enabled_platforms(brand_ref: str, *, brands_dir: Path | str | None = None) -> list[str]:
    """Return enabled platforms in canonical order for ``brand_ref``."""
    doc = find_brand(brand_ref, brands_dir=brands_dir)
    if doc is None:
        return []
    return [p for p in PLATFORMS if p in doc["platforms"] and doc["platforms"][p]["enabled"]]


def brand_signin(brand_ref: str, *, brands_dir: Path | str | None = None) -> dict[str, Any] | None:
    """Return the brand file's validated ``signin`` dict (or ``None`` if unset/unknown)."""
    doc = find_brand(brand_ref, brands_dir=brands_dir)
    if doc is None or not isinstance(doc.get("signin"), dict):
        return None
    return dict(doc["signin"])


def signin_email_for(brand: dict[str, Any], platform: str) -> str | None:
    """Return the sign-in email for ``platform`` from a brand doc's ``signin`` block, else ``None``."""
    signin = brand.get("signin")
    if not isinstance(signin, dict):
        return None
    norm_p = normalize_platform(platform)
    if not norm_p:
        return None
    route = str(signin.get("route") or "").strip().lower()
    if route == "gmail":
        return signin.get("gmail") or None
    if route == "devloop":
        if norm_p == "tiktok":
            return signin.get("tiktok_email") or None
        if norm_p == "instagram":
            return signin.get("instagram_email") or None
        if norm_p == "youtube":
            return signin.get("gmail") or None
    return None


def brand_signin_email(brand_ref: str, platform: str, *, brands_dir: Path | str | None = None) -> str | None:
    """Return the sign-in email for ``(brand_ref, platform)``, or ``None`` if unset/unknown."""
    doc = find_brand(brand_ref, brands_dir=brands_dir)
    return signin_email_for(doc, platform) if doc is not None else None


def expected_handle_for(brand: dict[str, Any], platform: str, *, device: str = "phone") -> str:
    """Return the expected account handle (without ``@``) from an in-memory brand doc.

    ``device="phone"`` (default) reads ``platforms.<app>.handle``.
    ``device="laptop"`` (or ``"chameleon"``) prefers ``device.chameleon_handles.<app>``
    when set and non-empty, otherwise falls back to ``platforms.<app>.handle``.
    """
    norm_p = normalize_platform(platform)
    if not isinstance(brand, dict) or not norm_p:
        return ""
    dev_kind = (device or "phone").strip().lower()
    if dev_kind in ("laptop", "chameleon"):
        chandles = (brand.get("device") or {}).get("chameleon_handles")
        if isinstance(chandles, dict):
            override = str(chandles.get(norm_p) or "").strip().lstrip("@")
            if override:
                return override
    plat_cfg = (brand.get("platforms") or {}).get(norm_p)
    if not isinstance(plat_cfg, dict):
        return ""
    return str(plat_cfg.get("handle") or "").strip().lstrip("@")


def brand_expected_handle(
    brand_ref: str,
    platform: str,
    *,
    device: str = "phone",
    brands_dir: Path | str | None = None,
) -> str:
    """Return the expected account handle (without ``@``) for ``(brand_ref, platform)``, or ``""``.

    ``device="phone"`` (default) uses ``platforms.<app>.handle``.
    ``device="laptop"`` uses ``device.chameleon_handles.<app>`` when set, else ``platforms.<app>.handle``.
    """
    doc = find_brand(brand_ref, brands_dir=brands_dir)
    if doc is None:
        return ""
    return expected_handle_for(doc, platform, device=device)


def brand_own_handles(brand_ref: str, *, brands_dir: Path | str | None = None) -> set[str]:
    """Return all normalized (lowercase, no ``@``) phone and laptop handles for ``brand_ref``."""
    doc = find_brand(brand_ref, brands_dir=brands_dir)
    if doc is None:
        return set()
    out: set[str] = set()
    for pcfg in (doc.get("platforms") or {}).values():
        if isinstance(pcfg, dict):
            h = str(pcfg.get("handle") or "").strip().lstrip("@").lower()
            if h:
                out.add(h)
    chandles = (doc.get("device") or {}).get("chameleon_handles")
    if isinstance(chandles, dict):
        for raw_h in chandles.values():
            h = str(raw_h or "").strip().lstrip("@").lower()
            if h:
                out.add(h)
    return out


def find_brand_by_space(user: int, *, brands_dir: Path | str | None = None) -> dict[str, Any] | None:
    """Return the brand doc currently assigned to Android ``user`` (0 | 10 | 11 | 12), or ``None``."""
    if isinstance(user, bool) or not isinstance(user, int) or user not in PHONE_SPACE_USERS:
        return None
    for doc in load_brands(brands_dir).values():
        if doc["device"].get("phone_space_user") == user:
            return doc
    return None


def build_brand_data(
    *,
    brand_id: str,
    name: str,
    topic: str = "",
    kind: str = "niche",
    aliases: list[str] | None = None,
    owner: str = "",
    notes: str = "",
    gaming: bool = False,
    keywords: list[str] | None = None,
    search_queries: list[str] | None = None,
    anchor_queries: list[str] | None = None,
    instagram_start_urls: list[dict[str, str]] | None = None,
    main_creator: dict[str, str] | None = None,
    fan_pages: list[dict[str, str]] | None = None,
    related_creators: list[dict[str, str]] | None = None,
    compound_roots: list[str] | None = None,
    fan_handle_patterns: list[str] | None = None,
    cooccur_groups: list[list[str]] | None = None,
    ocr_confusable_roots: list[str] | None = None,
    camel_split_allowed_short: list[str] | None = None,
    platform_seeds: dict[str, list[dict[str, Any]]] | None = None,
    image_check_enabled: bool = False,
    platforms: list[str] | dict[str, dict[str, Any]] | None = None,
    email_types: dict[str, str] | None = None,
    handles: dict[str, str] | None = None,
    tiktok_package: str = "",
    signin: dict[str, Any] | None = None,
    device_mode: str = "laptop",
    phone_space_user: int | None = None,
    phone_model: str = "",
    chameleon_folder_id: str = "",
    chameleon_profile_ids: dict[str, str] | None = None,
    chameleon_handles: dict[str, str] | None = None,
    proxy_id: str = "",
    language: str = "English",
    region: str = "US",
    target_locale: str = "en-US",
    timezone: str = "America/New_York",
    test_brand: bool = False,
    uncapped: bool = False,
    warmup_speed: str = "fast",
    max_writes_per_session: int | None = None,
    max_comments_per_session: int | None = None,
    max_searches_per_day: int | None = None,
    posting_per_day: int | None = None,
) -> dict[str, Any]:
    """Construct and validate a canonical brand file dict with safe defaults."""
    route_defaults: dict[str, str] = {}
    signin_payload: Any = None
    if signin is not None:
        if isinstance(signin, dict):
            signin_payload = dict(signin)
            raw_route = str(signin_payload.get("route") or "").strip().lower()
            if raw_route in SIGNIN_ROUTE_EMAIL_TYPES:
                route_defaults = SIGNIN_ROUTE_EMAIL_TYPES[raw_route]
            for fld in ("gmail", "tiktok_email", "instagram_email"):
                if fld in signin_payload and signin_payload[fld] == "":
                    signin_payload[fld] = None
        else:
            signin_payload = signin

    plat_map: dict[str, dict[str, Any]] = {}
    if isinstance(platforms, dict):
        for pkey, cfg in platforms.items():
            norm_p = normalize_platform(pkey)
            if not norm_p:
                raise BrandFileError(f"platforms.{pkey}: unknown platform")
            pdict = dict(cfg)
            raw_et = str(pdict.get("email_type") or "")
            pdict["email_type"] = (
                normalize_email_type(raw_et, norm_p)
                if raw_et.strip()
                else route_defaults.get(norm_p, normalize_email_type("", norm_p))
            )
            pdict.setdefault("enabled", True)
            pdict.setdefault("handle", "")
            plat_map[norm_p] = pdict
    else:
        enabled_list = [normalize_platform(p) for p in (platforms or list(PLATFORMS))]
        enabled_set = {p for p in enabled_list if p}
        if not enabled_set:
            raise BrandFileError("platforms: must include at least one valid platform")
        etypes = email_types or {}
        hmap = handles or {}
        for p in PLATFORMS:
            if p not in enabled_set:
                continue
            raw_et = str(etypes.get(p) or "")
            resolved_et = (
                normalize_email_type(raw_et, p)
                if raw_et.strip()
                else route_defaults.get(p, normalize_email_type("", p))
            )
            entry: dict[str, Any] = {
                "enabled": True,
                "handle": str(hmap.get(p) or "").strip().lstrip("@"),
                "email_type": resolved_et,
            }
            if p == "tiktok" and tiktok_package:
                entry["package"] = tiktok_package
            plat_map[p] = entry

    alias_list = list(aliases or [])
    if name.strip().lower() not in [a.strip().lower() for a in alias_list]:
        alias_list.insert(0, name.strip().lower())

    raw = {
        "schema_version": SCHEMA_VERSION,
        "brand_id": brand_id.strip().lower(),
        "brand_key": brand_key_for(brand_id),
        "name": name,
        "aliases": alias_list,
        "kind": kind,
        "owner": owner,
        "notes": notes,
        "niche": {
            "topic": topic or name,
            "gaming": gaming,
            "keywords": list(keywords or []),
            "search_queries": list(search_queries or []),
            "anchor_queries": list(anchor_queries or []),
            "instagram_start_urls": list(instagram_start_urls or []),
            "main_creator": main_creator if main_creator is not None else {"name": topic or name, "handle": ""},
            "fan_pages": list(fan_pages or []),
            "related_creators": list(related_creators or []),
            "compound_roots": list(compound_roots or []),
            "fan_handle_patterns": list(fan_handle_patterns or []),
            "cooccur_groups": [list(g) for g in (cooccur_groups or [])],
            "ocr_confusable_roots": list(ocr_confusable_roots or []),
            "camel_split_allowed_short": list(camel_split_allowed_short or []),
            "platform_seeds": dict(platform_seeds or {}),
            "image_check_enabled": image_check_enabled,
        },
        "platforms": plat_map,
        "device": {
            "mode": device_mode,
            "phone_space_user": phone_space_user,
            "phone_model": phone_model,
            "chameleon_folder_id": chameleon_folder_id,
            "chameleon_profile_ids": dict(chameleon_profile_ids or {}),
        },
        "proxy_id": proxy_id,
        "locale": {
            "language": language,
            "region": region,
            "target_locale": target_locale,
            "timezone": timezone,
        },
        "caps": {
            "test_brand": test_brand,
            "uncapped": uncapped,
            "warmup_speed": warmup_speed,
            "max_writes_per_session": max_writes_per_session,
            "max_comments_per_session": max_comments_per_session,
            "max_searches_per_day": max_searches_per_day,
            "posting_per_day": posting_per_day,
        },
    }
    if chameleon_handles is not None:
        raw["device"]["chameleon_handles"] = dict(chameleon_handles)
    if signin_payload is not None:
        raw["signin"] = signin_payload
    return validate_brand_data(raw)


def dumps_brand_data(data: dict[str, Any]) -> str:
    """Serialize a validated brand file deterministically (UTF-8, 2-space indent, LF)."""
    validated = validate_brand_data(data)
    return json.dumps(validated, indent=2, ensure_ascii=False) + "\n"


@contextmanager
def _brands_file_lock(directory: Path, timeout_s: float = 10.0) -> Iterator[None]:
    """Serialize brand-file mutations across threads (RLock) and processes (.brands.lock).

    Reentrant for the same thread and directory so callers wrapping a read-modify-save sequence
    in ``_brands_file_lock(bdir)`` can call ``save_brand_file()`` without deadlocking on Windows.
    """
    resolved = directory.resolve()
    lock_key = (threading.get_ident(), str(resolved))
    with _SAVE_LOCK:
        depth = _LOCK_DEPTH.get(lock_key, 0)
        if depth > 0:
            _LOCK_DEPTH[lock_key] = depth + 1
            try:
                yield
            finally:
                _LOCK_DEPTH[lock_key] -= 1
            return
        resolved.mkdir(parents=True, exist_ok=True)
        lock_path = resolved / ".brands.lock"
        fh = lock_path.open("a+b")
        locked = False
        try:
            if os.name == "nt":
                import msvcrt

                if lock_path.stat().st_size == 0:
                    fh.write(b"\0")
                    fh.flush()
                deadline = time.monotonic() + timeout_s
                while True:
                    fh.seek(0)
                    try:
                        msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
                        locked = True
                        break
                    except OSError as exc:
                        if time.monotonic() >= deadline:
                            raise BrandFileError(f"{lock_path}: timed out waiting for brand file lock") from exc
                        time.sleep(0.01)
            else:
                import fcntl

                deadline = time.monotonic() + timeout_s
                while True:
                    try:
                        fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                        locked = True
                        break
                    except OSError as exc:
                        if time.monotonic() >= deadline:
                            raise BrandFileError(f"{lock_path}: timed out waiting for brand file lock") from exc
                        time.sleep(0.01)
            _LOCK_DEPTH[lock_key] = 1
            yield
        finally:
            _LOCK_DEPTH.pop(lock_key, None)
            if locked:
                try:
                    if os.name == "nt":
                        import msvcrt

                        fh.seek(0)
                        msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
                    else:
                        import fcntl

                        fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
                except OSError:
                    pass
            try:
                fh.close()
            except OSError:
                pass


def save_brand_file(data: dict[str, Any], brands_dir: Path | str | None = None) -> Path:
    """Validate and atomically write ``<brands_dir>/<brand_id>.json`` under thread + file locks."""
    validated = validate_brand_data(data)
    directory = Path(brands_dir).resolve() if brands_dir is not None else default_brands_dir().resolve()
    with _brands_file_lock(directory):
        target = (directory / f"{validated['brand_id']}.json").resolve()
        if not target.is_relative_to(directory):
            raise BrandFileError(f"brand_id: path escapes brands_dir: {validated['brand_id']!r}")
        for existing in sorted(directory.glob("*.json")):
            if existing.name == "schema.json" or existing.name.startswith((".", "_")):
                continue
            estem = existing.stem.strip().lower()
            if estem == validated["brand_id"]:
                continue
            if brand_key_for(estem) == validated["brand_key"]:
                raise BrandFileError(
                    f"{validated['brand_id']!r}: duplicate brand_key {validated['brand_key']!r} "
                    f"already used by {estem!r}"
                )
        space_user = validated["device"].get("phone_space_user")
        if space_user is not None:
            for existing in sorted(directory.glob("*.json")):
                if existing.name == "schema.json" or existing.name.startswith((".", "_")):
                    continue
                if existing.resolve() == target.resolve():
                    continue
                try:
                    other = json.loads(existing.read_text(encoding="utf-8"))
                except (OSError, UnicodeDecodeError, json.JSONDecodeError):
                    continue
                other_space = (other.get("device") or {}).get("phone_space_user") if isinstance(other, dict) else None
                if other_space == space_user:
                    other_id = other.get("brand_id") or existing.stem
                    raise BrandFileError(
                        f"device.phone_space_user: Android User {space_user} is already assigned to {other_id!r}"
                    )
        tmp = directory / f".{validated['brand_id']}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp"
        text = dumps_brand_data(validated)
        try:
            tmp.write_text(text, encoding="utf-8", newline="\n")
            os.replace(tmp, target)
        finally:
            if tmp.exists():
                try:
                    tmp.unlink()
                except OSError:
                    pass
        clear_cache()
        return target


def delete_brand_file(brand_id: str, brands_dir: Path | str | None = None) -> bool:
    """Delete ``<brands_dir>/<brand_id>.json`` if it exists. Returns True if removed."""
    clean = (brand_id or "").strip().lower()
    if not is_valid_brand_id(clean):
        return False
    directory = Path(brands_dir).resolve() if brands_dir is not None else default_brands_dir().resolve()
    target = (directory / f"{clean}.json").resolve()
    if not target.is_relative_to(directory) or not directory.is_dir():
        return False
    with _brands_file_lock(directory):
        if not target.is_file():
            return False
        target.unlink()
        clear_cache()
        return True

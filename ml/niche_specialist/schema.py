"""Data schema, brand summary formatting, grouped splitting, and zero-leakage auditing for M1."""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Mapping, Sequence

from . import VISUAL_CLASS_TO_ID, VISUAL_CLASSES

# Off-limits brand guards (mirrors robotapp.warmup.niche_core.OFF_LIMITS_BRANDS).
OFF_LIMITS_BRAND_IDS: frozenset[str] = frozenset({"a71775cde9e44208b00c71b2be00fdce"})
_OFF_LIMITS_BRAND_TOKENS: tuple[str, ...] = (
    "gta6",
    "gta 6",
    "gtavi",
    "gta vi",
    "grand theft auto 6",
    "grand theft auto vi",
    "grandtheftauto6",
    "grandtheftautovi",
)
_HASHTAG_RE = re.compile(r"#([A-Za-z0-9_\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af]+)")


def clean_text(value: str | None, max_chars: int = 512) -> str:
    """NFKC-normalize, strip invisible/bidi control chars, collapse whitespace, and cap length."""
    if not value:
        return ""
    norm = unicodedata.normalize("NFKC", str(value))
    stripped = "".join(ch for ch in norm if unicodedata.category(ch) not in ("Cf", "Cc") or ch in ("\n", "\t"))
    collapsed = " ".join(stripped.replace("\xa0", " ").split()).strip()
    if max_chars > 0 and len(collapsed) > max_chars:
        return collapsed[:max_chars].rstrip()
    return collapsed


def norm_handle(value: str | None) -> str:
    """Normalize @handle or profile URL to lowercase handle."""
    s = clean_text(value, max_chars=128).split("?")[0].split("#")[0].strip().rstrip("/")
    if not s:
        return ""
    if "://" in s:
        rest = s.split("://", 1)[1]
        s = "/" + rest.split("/", 1)[1] if "/" in rest else ""
    if "/@" in s:
        s = s.split("/@", 1)[1].split("/", 1)[0]
    elif "/" in s:
        s = s.rsplit("/", 1)[-1]
    return s.lstrip("@").strip().lower()


def is_off_limits_brand_ref(brand_ref: str | None) -> bool:
    """True when ``brand_ref`` identifies an off-limits brand (GTA 6 Clips)."""
    raw = clean_text(brand_ref, max_chars=128).lower()
    if not raw:
        return False
    compact = re.sub(r"[^a-z0-9]+", "", raw)
    if compact in OFF_LIMITS_BRAND_IDS:
        return True
    if len(compact) >= 8 and any(b.startswith(compact) or compact.startswith(b[:8]) for b in OFF_LIMITS_BRAND_IDS):
        return True
    return any(tok in raw or tok.replace(" ", "") in compact for tok in _OFF_LIMITS_BRAND_TOKENS)


def extract_hashtags(caption: str | None) -> tuple[str, ...]:
    """Extract ordered unique lowercase hashtags from ``caption``."""
    if not caption:
        return ()
    seen: set[str] = set()
    out: list[str] = []
    for m in _HASHTAG_RE.finditer(caption):
        tag = m.group(1).lower()
        if tag and tag not in seen:
            seen.add(tag)
            out.append(tag)
    return tuple(out)


@dataclass(frozen=True)
class BrandProfile:
    """Compact brand representation used to construct M1a brand summaries and M1b visual mappings."""

    brand_key: str
    brand_id: str
    name: str
    topic: str
    gaming: bool
    keywords: tuple[str, ...] = ()
    creators: tuple[str, ...] = ()
    search_queries: tuple[str, ...] = ()
    visual_positive_classes: tuple[str, ...] = ()
    visual_veto_classes: tuple[str, ...] = (
        "tiktok_shop_product_ad",
        "cosplay_live_action",
        "off_niche_lifestyle_pets_food",
        "blank_text_screen_or_ui",
    )
    unseen_holdout_brand: bool = False

    def summary_text(self, max_keywords: int = 18) -> str:
        """Canonical ``[brand_niche_summary]`` text fed as segment A to M1a."""
        kw_sample = ", ".join(self.keywords[:max_keywords])
        cr_sample = ", ".join(self.creators[:8])
        q_sample = ", ".join(self.search_queries[:5])
        parts = [
            f"brand: {clean_text(self.name, 80)}",
            f"topic: {clean_text(self.topic, 80)}",
            f"gaming: {'yes' if self.gaming else 'no'}",
        ]
        if cr_sample:
            parts.append(f"creators: {clean_text(cr_sample, 160)}")
        if kw_sample:
            parts.append(f"keywords: {clean_text(kw_sample, 240)}")
        if q_sample:
            parts.append(f"queries: {clean_text(q_sample, 160)}")
        return " | ".join(parts)


def format_feed_item_text(
    *,
    platform: str = "",
    author: str = "",
    display_name: str = "",
    caption: str = "",
    hashtags: Sequence[str] = (),
    audio: str = "",
    search_topic: str = "",
    ocr_text: str = "",
) -> str:
    """Canonical ``[author | caption | hashtags | audio | ocr]`` text fed as segment B to M1a."""
    clean_author = norm_handle(author)
    clean_disp = clean_text(display_name, 80)
    clean_cap = clean_text(caption, 320)
    tags = tuple(dict.fromkeys([*(t.lstrip("#").lower() for t in hashtags if t), *extract_hashtags(clean_cap)]))
    clean_audio = clean_text(audio, 100)
    clean_topic = clean_text(search_topic, 80)
    clean_ocr = clean_text(ocr_text, 180)
    plat = clean_text(platform, 24).lower()

    parts: list[str] = []
    if plat:
        parts.append(f"platform: {plat}")
    if clean_author and clean_disp and clean_disp.lower() != clean_author:
        parts.append(f"author: @{clean_author} ({clean_disp})")
    elif clean_author:
        parts.append(f"author: @{clean_author}")
    elif clean_disp:
        parts.append(f"author: {clean_disp}")
    else:
        parts.append("author: unknown")
    parts.append(f"caption: {clean_cap or 'none'}")
    if tags:
        parts.append(f"hashtags: {' '.join('#' + t for t in tags[:12])}")
    if clean_audio:
        parts.append(f"audio: {clean_audio}")
    if clean_topic:
        parts.append(f"topic: {clean_topic}")
    if clean_ocr:
        parts.append(f"ocr: {clean_ocr}")
    return " | ".join(parts)


@dataclass(frozen=True)
class TextSample:
    """One labeled (brand_summary, feed_item) training or evaluation record for M1a."""

    sample_id: str
    group_id: str
    brand_key: str
    brand_summary: str
    item_text: str
    platform: str
    author: str
    display_name: str
    caption: str
    audio: str
    ocr_text: str
    niche_label: int           # 1 = on-niche for brand_key, 0 = off-niche / ad / cosplay / wrong-brand
    ad_sponsor_label: int      # 1 = ad / TikTok Shop / paid promo / spam, 0 = organic
    quality_label: int         # 1 = substantive watchable content, 0 = blank / spam / chrome / ad
    bucket: str                # "positive_standard" | "positive_sparse" | "negative_off_niche" | "negative_cross_brand" | "negative_ad" | "negative_cosplay"
    source: str                # e.g. "local_nichebench", "local_s11", "local_sst", "local_warmup_db", "twitch_gql", "youtube_rss", "hf_public"
    is_caption_sparse: bool = False
    is_unseen_brand: bool = False
    extra_keywords: tuple[str, ...] = ()
    teacher_probs: dict[str, float] | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class VisionSample:
    """One labeled visual record for M1b (local crop or Colab-downloadable public thumbnail URL)."""

    sample_id: str
    group_id: str
    brand_key: str
    visual_class: str
    visual_class_id: int
    niche_label: int           # 1 = matches brand_key visual taxonomy, 0 = off-niche/veto
    is_veto: bool              # True for cosplay / ad / off-niche / non-vtuber anime / blank
    source: str
    image_url: str = ""        # Public HTTPS thumbnail URL (downloaded on Colab for large visual sets)
    local_path: str = ""       # Relative/local path for offline frozen visual eval (never bundled raw phone shots)
    caption_hint: str = ""
    author: str = ""
    platform: str = ""
    is_unseen_brand: bool = False
    already_cropped: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def stable_hash_id(*parts: str, length: int = 16) -> str:
    joined = "|".join(clean_text(p, 256).lower() for p in parts)
    return hashlib.sha256(joined.encode("utf-8")).hexdigest()[:length]


def make_group_id(*, author: str = "", clip_id: str = "", caption: str = "", fallback: str = "") -> str:
    """Canonical leakage-prevention group key (groups by creator handle when known, else clip/content hash)."""
    h = norm_handle(author)
    if h and h not in {"unknown", "anon", "anonymous", "user", "creator", "none"}:
        return f"creator:{h}"
    c = clean_text(clip_id, 128).lower()
    if c:
        return f"clip:{c}"
    cap = clean_text(caption, 160).lower()
    if cap:
        return f"cap:{stable_hash_id(cap, length=12)}"
    return f"item:{stable_hash_id(fallback or 'empty', length=12)}"


def assign_group_split(
    group_id: str,
    *,
    is_unseen_brand: bool = False,
    seed: int = 20261217,
    val_ratio: float = 0.12,
    test_ratio: float = 0.14,
) -> str:
    """Deterministic split assignment: ``'frozen_test'``, ``'val'``, or ``'train'`` with zero group overlap."""
    if is_unseen_brand:
        return "frozen_test"
    digest = hashlib.sha256(f"{seed}|{group_id}".encode("utf-8")).digest()
    bucket = int.from_bytes(digest[:8], "big") / float(1 << 64)
    if bucket < test_ratio:
        return "frozen_test"
    if bucket < test_ratio + val_ratio:
        return "val"
    return "train"


def write_jsonl(path: Path, records: Sequence[Mapping[str, Any]]) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as fh:
        for rec in records:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
    return len(records)


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    out: list[dict[str, Any]] = []
    with path.open("r", encoding="utf-8") as fh:
        for line in fh:
            s = line.strip()
            if s:
                out.append(json.loads(s))
    return out


def audit_zero_leakage(
    train_rows: Sequence[Mapping[str, Any]],
    val_rows: Sequence[Mapping[str, Any]],
    test_rows: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """Verify ZERO group_id, creator handle, clip sample_id, and exact item_text leakage into frozen_test."""
    def _collect(rows: Sequence[Mapping[str, Any]]) -> tuple[set[str], set[str], set[str], set[str]]:
        groups = {str(r.get("group_id") or "") for r in rows if r.get("group_id")}
        ids = {str(r.get("sample_id") or "") for r in rows if r.get("sample_id")}
        creators = {
            norm_handle(str(r.get("author") or ""))
            for r in rows
            if norm_handle(str(r.get("author") or "")) not in ("", "unknown", "anon")
        }
        texts = {
            clean_text(str(r.get("caption") or ""), 200).lower()
            for r in rows
            if len(clean_text(str(r.get("caption") or ""), 200)) >= 24
        }
        return groups, ids, creators, texts

    tr_g, tr_id, tr_cr, tr_tx = _collect(train_rows)
    va_g, va_id, va_cr, va_tx = _collect(val_rows)
    te_g, te_id, te_cr, te_tx = _collect(test_rows)

    unseen_train_brands = {str(r.get("brand_key")) for r in train_rows if r.get("is_unseen_brand")}
    unseen_val_brands = {str(r.get("brand_key")) for r in val_rows if r.get("is_unseen_brand")}
    unseen_test_brands = {str(r.get("brand_key")) for r in test_rows if r.get("is_unseen_brand")}
    train_brands = {str(r.get("brand_key")) for r in train_rows}
    val_brands = {str(r.get("brand_key")) for r in val_rows}

    report = {
        "train_val_group_overlap": len(tr_g & va_g),
        "train_test_group_overlap": len(tr_g & te_g),
        "val_test_group_overlap": len(va_g & te_g),
        "train_test_sample_id_overlap": len(tr_id & te_id),
        "val_test_sample_id_overlap": len(va_id & te_id),
        "train_test_creator_overlap": len(tr_cr & te_cr),
        "val_test_creator_overlap": len(va_cr & te_cr),
        "train_test_caption_overlap": len(tr_tx & te_tx),
        "unseen_brand_in_train_or_val": len(unseen_train_brands | unseen_val_brands | (unseen_test_brands & (train_brands | val_brands))),
        "unseen_test_brands": sorted(unseen_test_brands),
    }
    report["passed"] = (
        report["train_val_group_overlap"] == 0
        and report["train_test_group_overlap"] == 0
        and report["val_test_group_overlap"] == 0
        and report["train_test_sample_id_overlap"] == 0
        and report["val_test_sample_id_overlap"] == 0
        and report["train_test_creator_overlap"] == 0
        and report["val_test_creator_overlap"] == 0
        and report["train_test_caption_overlap"] == 0
        and report["unseen_brand_in_train_or_val"] == 0
    )
    return report


def infer_visual_classes_for_brand(brand_key: str, *, gaming: bool = False, keywords: Sequence[str] = ()) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Map any known or unseen brand to default positive & veto visual classes."""
    key = (brand_key or "").strip().lower()
    kw_blob = " ".join(str(k).lower() for k in keywords)
    if key in ("a3fbbea9", "vtubers", "vtubers clips") or "vtuber" in kw_blob or "hololive" in kw_blob:
        return (
            ("vtuber_avatar",),
            (
                "non_vtuber_anime_art",
                "cosplay_live_action",
                "tiktok_shop_product_ad",
                "off_niche_lifestyle_pets_food",
                "blank_text_screen_or_ui",
            ),
        )
    if key in ("42637bcb", "timmy", "timmy clips", "skiimasktimmy") or any(
        t in kw_blob for t in ("extraction shooter", "fps", "valorant", "siege", "tarkov", "pistol only", "warzone", "apex", "cs2")
    ):
        return (
            ("fps_shooter_gameplay", "streamer_facecam_gaming"),
            ("tiktok_shop_product_ad", "cosplay_live_action", "off_niche_lifestyle_pets_food", "blank_text_screen_or_ui"),
        )
    if key in ("a271b3cb", "speed", "ishowspeed", "speed expedia clips") or any(
        t in kw_blob for t in ("ishowspeed", "expedia", "travel", "irl")
    ):
        return (
            ("irl_travel_vlog", "streamer_facecam_gaming", "fps_shooter_gameplay", "open_world_sandbox_gaming"),
            ("tiktok_shop_product_ad", "cosplay_live_action", "off_niche_lifestyle_pets_food", "blank_text_screen_or_ui"),
        )
    if key in ("f3a1aa5a", "g2g", "g2gchannel", "g2gchannel clips") or any(
        t in kw_blob for t in ("nba", "nfl", "boxing", "sports debate", "college football")
    ):
        return (
            ("sports_debate_highlights", "streamer_facecam_gaming"),
            ("tiktok_shop_product_ad", "cosplay_live_action", "off_niche_lifestyle_pets_food", "blank_text_screen_or_ui"),
        )
    if any(t in kw_blob for t in ("mcoc", "marvel contest", "mobile legends", "mlbb", "free fire", "pubg mobile", "brawl stars", "tekken", "street fighter", "fighting")):
        return (
            ("mobile_fighting_moba_gaming", "streamer_facecam_gaming"),
            ("tiktok_shop_product_ad", "cosplay_live_action", "off_niche_lifestyle_pets_food", "blank_text_screen_or_ui"),
        )
    if any(t in kw_blob for t in ("minecraft", "roblox", "gta", "open world", "sandbox", "elden ring", "rp")):
        return (
            ("open_world_sandbox_gaming", "streamer_facecam_gaming"),
            ("tiktok_shop_product_ad", "cosplay_live_action", "off_niche_lifestyle_pets_food", "blank_text_screen_or_ui"),
        )
    if gaming:
        return (
            ("fps_shooter_gameplay", "open_world_sandbox_gaming", "mobile_fighting_moba_gaming", "streamer_facecam_gaming"),
            ("tiktok_shop_product_ad", "cosplay_live_action", "off_niche_lifestyle_pets_food", "blank_text_screen_or_ui"),
        )
    return (
        ("streamer_facecam_gaming", "irl_travel_vlog", "sports_debate_highlights"),
        ("tiktok_shop_product_ad", "off_niche_lifestyle_pets_food", "blank_text_screen_or_ui"),
    )


def validate_visual_class(name: str) -> int:
    if name not in VISUAL_CLASS_TO_ID:
        raise ValueError(f"Unknown visual_class {name!r}; expected one of {VISUAL_CLASSES}")
    return VISUAL_CLASS_TO_ID[name]

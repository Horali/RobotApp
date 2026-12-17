"""Shared pure-Python niche detection, signals, and auto-learned creators (stdlib only).

Canonical single source of truth shared between RobotApp (phone warmup) and ClipMaker (laptop
Chameleon browser workers).  Keep this module 100% standalone (Python standard library only, zero
``robotapp`` or ``clipmaker`` imports) so ClipMaker can vendor it verbatim via
``tools/sync_laptop_rules.py`` and verify byte-for-byte parity with ``--check``.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import os
import re
import threading
import time
import unicodedata
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

if os.name == "nt":
    import msvcrt
else:
    import fcntl

WIB = timezone(timedelta(hours=7))

G2G_BRAND_ID = "f3a1aa5ae667442fb1f2b799ccad30c7"
VTUBERS_BRAND_ID = "a3fbbea9b9fb493bb1473577aa94ad95"
OFF_LIMITS_BRANDS: frozenset[str] = frozenset({"a71775cde9e44208b00c71b2be00fdce"})
_OFF_LIMITS_NAMES: tuple[str, ...] = (
    "gta6",
    "gta 6",
    "gtavi",
    "gta vi",
    "grand theft auto",
    "grandtheftauto",
)

KIND_NICHE = "niche"
KIND_OFF = "off"
KIND_OWED = "owed"
KIND_UNKNOWN = "unknown"

GAMING_WORDS: frozenset[str] = frozenset(
    {
        "gaming",
        "gamer",
        "gamers",
        "gameplay",
        "twitch",
        "streamer",
        "streamers",
        "stream",
        "fps",
        "r6",
        "siege",
        "rainbow six",
        "valorant",
        "fortnite",
        "warzone",
        "apex",
        "csgo",
        "cs2",
        "minecraft",
        "roblox",
        "esports",
        "clutch",
        "ranked",
        "jynxzi",
        "kai cenat",
        "kaicenat",
        "ishowspeed",
        "xqc",
        "adin ross",
        "pokimane",
        "mrbeast",
    }
)
GENERIC_QUERY_WORDS: frozenset[str] = frozenset(
    {
        "best",
        "funny",
        "moments",
        "moment",
        "highlights",
        "clips",
        "clip",
        "top",
        "the",
        "and",
        "of",
        "streamer",
        "twitch",
    }
)
COMMON_WORDS: frozenset[str] = frozenset(
    {
        "only", "challenge", "with", "from", "this", "that", "these", "those", "your", "you", "what", "when",
        "where", "which", "why", "how", "who", "will", "just", "like", "love", "more", "most", "much", "very",
        "really", "into", "over", "about", "after", "before", "then", "than", "them", "they", "their", "there",
        "here", "have", "has", "had", "been", "being", "were", "was", "are", "not", "but", "all", "any", "some",
        "every", "each", "one", "two", "three", "first", "last", "next", "new", "old", "good", "great", "big",
        "small", "full", "part", "time", "times", "day", "days", "week", "year", "today", "live", "video",
        "videos", "reel", "reels", "shorts", "short", "post", "watch", "watching", "react", "reaction",
        "reactions", "edit", "edits", "viral", "trending", "fyp", "foryou", "compilation", "epic", "insane",
        "crazy", "wild", "fail", "fails", "win", "wins", "vs", "versus", "official", "channel", "account",
        "fan", "fans", "life", "world", "people", "make", "made", "get", "got", "go", "going",
    }
)

# ---------------------------------------------------------------------------
# Unicode, handle, and text normalization
# ---------------------------------------------------------------------------
_INVISIBLE_RE = re.compile(r"[\u200b-\u200f\u202a-\u202e\u2060\u2066-\u2069\ufeff]")
_CAMEL_SPLIT_RE = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")
# U+FFFC / U+FFF4 are inline markers in text (TikTok's verified badge after a handle).
_NOT_HANDLE_CHARS = frozenset("\ufffc\ufff4")
_HANDLE_URL_AT_RE = re.compile(r"/@([^/?#]+)")
_HANDLE_PATH_SUFFIX_RE = re.compile(
    r"/(?:reels?|videos?|shorts|featured|streams|playlists|community|about|posts|tagged)(?:/.*)?$",
    re.I,
)


def strip_bidi(text: str) -> str:
    """Remove Unicode format/bidi control chars (e.g. LRM/LRI/PDI) and inline-image marks."""
    return "".join(
        ch for ch in (text or "") if unicodedata.category(ch) != "Cf" and ch not in _NOT_HANDLE_CHARS
    ).strip()


def norm_handle(value: str) -> str:
    """Normalize ``@User``, ``/@User?x=1``, profile URLs, or ``handle:@user`` to lowercase ``user``."""
    v = strip_bidi(unicodedata.normalize("NFKC", value or "")).split("?")[0].split("#")[0].strip().rstrip("/")
    if not v:
        return ""
    if v.lower().startswith("handle:"):
        v = v[len("handle:") :].strip()
    if "://" in v:
        rest = v.split("://", 1)[1]
        v = "/" + rest.split("/", 1)[1] if "/" in rest else ""
    if not v:
        return ""
    m_at = _HANDLE_URL_AT_RE.search(v)
    if m_at:
        v = m_at.group(1)
    else:
        v = _HANDLE_PATH_SUFFIX_RE.sub("", v).rstrip("/")
        if "/" in v:
            v = v.rsplit("/", 1)[-1]
    return v.strip().lstrip("@").strip().lower()


def is_own_account(creator: str, own_handles: set[str] | frozenset[str]) -> bool:
    """True when ``creator`` matches any of our own brand handles (never cross-engage)."""
    c = norm_handle(creator)
    if not c:
        return False
    normalized = {norm_handle(h) for h in own_handles if norm_handle(h)}
    return c in normalized


def _clean_words(items: Any) -> list[str]:
    out: list[str] = []
    for item in items or []:
        if not isinstance(item, str):
            continue
        for part in item.split(","):
            p = " ".join(part.lower().split())
            if p:
                out.append(p)
    return out


def _usable_word(w: str, min_len: int = 4) -> bool:
    return (
        len(w) >= min_len
        and not w.isdigit()
        and w not in GENERIC_QUERY_WORDS
        and w not in COMMON_WORDS
    )


def niche_keywords(queries: list[str], persona_keywords: list[str] | None = None) -> set[str]:
    """Keywords for the niche gate: GAMING_WORDS, persona words, and short query phrases."""
    kw = set(GAMING_WORDS)
    own = _clean_words(persona_keywords)
    for k in own:
        if k.isdigit():
            continue
        if (
            " " in k
            or _usable_word(k, 3)
            or (len(k) >= 2 and any(c.isdigit() for c in k) and any(c.isalpha() for c in k))
        ):
            kw.add(k)
    for q in _clean_words(queries):
        words = q.split()
        if len(words) <= 3 and not q.isdigit():
            kw.add(q)
        if not own:
            kw.update(w for w in words if _usable_word(w))
    return {k for k in kw if k not in COMMON_WORDS and not k.isdigit()}


def own_keywords(persona_keywords: Any, queries: Any) -> list[str]:
    """Niche words for a brand not in ``BRANDS`` (never adds generic gaming words)."""
    kw = niche_keywords(list(queries or []), list(persona_keywords or []))
    explicit = set(_clean_words(persona_keywords))
    gaming = set(GAMING_WORDS) - explicit
    return sorted(k for k in kw if k not in gaming and not k.isdigit())


def split_camel_text(text: str) -> str:
    """Insert spaces at ASCII camelCase boundaries without altering non-ASCII text."""
    return _CAMEL_SPLIT_RE.sub(" ", text or "")


def normalize_niche_text(text: str) -> str:
    """NFKC-normalize, strip invisible/bidi marks, lowercase, and separate hashtag/handle delimiters."""
    cleaned = _INVISIBLE_RE.sub("", unicodedata.normalize("NFKC", text or ""))
    for sep in ("#", "_", ".", "\u30fb", "\u00b7"):
        cleaned = cleaned.replace(sep, " ")
    return " ".join(cleaned.lower().split())


def niche_match(text: str, keywords: set[str]) -> str:
    """Return the longest matching niche keyword/phrase in ``text``, else empty string."""
    t = normalize_niche_text(text)
    if not t:
        return ""
    for kw in sorted(keywords, key=len, reverse=True):
        norm_kw = normalize_niche_text(kw)
        if norm_kw and re.search(rf"(?<![a-z0-9]){re.escape(norm_kw)}(?![a-z0-9])", t):
            return kw
    return ""


def is_off_niche(text: str, keywords: set[str]) -> bool:
    """True when readable ``text`` does not match any niche keyword."""
    return bool(keywords) and bool((text or "").strip()) and not niche_match(text, keywords)


def stable_target_id(platform: str, creator: str, caption: str, explicit_id: str = "") -> str:
    """Deterministic ledger key for content targets and learned-creator deduplication."""
    clean_id = (explicit_id or "").strip()
    if clean_id:
        return clean_id
    author = norm_handle(creator)
    norm_cap = " ".join((caption or "").lower().split())[:160]
    if not author and not norm_cap:
        return ""
    prefix = (platform or "xx").lower()[:2]
    author_part = author or "anon"
    digest = hashlib.sha1(f"{prefix}|{author_part}|{norm_cap}".encode("utf-8")).hexdigest()[:12]
    return f"{prefix}:{author_part}:{digest}"


# ---------------------------------------------------------------------------
# Structured multi-field signals (used by both phone XML/OCR and laptop DOM)
# ---------------------------------------------------------------------------
def clean_signal_text(value: str | None) -> str:
    return " ".join(strip_bidi(value or "").replace("\xa0", " ").split()).strip()


def dedupe_signal_texts(items: list[str] | tuple[str, ...]) -> tuple[str, ...]:
    out: list[str] = []
    seen: set[str] = set()
    for raw in items:
        val = clean_signal_text(raw)
        if not val:
            continue
        key = val.casefold()
        if key not in seen:
            seen.add(key)
            out.append(val)
    return tuple(out)


def _loose_audio_key(value: str) -> str:
    cleaned = clean_signal_text(unicodedata.normalize("NFKC", value or "")).rstrip(".…").strip().casefold()
    return re.sub(r"[^a-z0-9\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af]+", "", cleaned)


def is_audio_owned_by_creator(
    audio: str,
    handles: list[str] | tuple[str, ...] = (),
    display_name: str = "",
) -> bool:
    """True only when ``audio`` clearly matches this video's creator (fail-closed on empty creator or short prefix)."""
    raw_audio = clean_signal_text(audio)
    if not raw_audio:
        return False
    creator_keys: list[str] = []
    for raw in (*handles, display_name):
        s = str(raw or "").strip()
        if not s:
            continue
        k = _loose_audio_key(norm_handle(s) if s.startswith(("@", "/")) else s)
        if k and k not in creator_keys:
            creator_keys.append(k)
    if not creator_keys:
        return False
    stripped = re.sub(
        r"^(?:sound:\s*)?(?:original\s+(?:sound|audio)|suara\s+asli|audio\s+asli)\s*(?:-|by)?\s*",
        "",
        raw_audio,
        flags=re.I,
    ).strip()
    segs = [stripped] + [p.strip() for p in re.split(r"\s+(?:-|·|•|\||by)\s+", stripped, flags=re.I) if p.strip()]
    for seg in segs:
        seg_key = _loose_audio_key(seg)
        if not seg_key:
            continue
        for ckey in creator_keys:
            if seg_key == ckey:
                return True
            if min(len(seg_key), len(ckey)) >= 8 and (
                ckey.startswith(seg_key) or seg_key.startswith(ckey)
            ):
                return True
    return False


def is_ad_signal(signals: "NicheSignals | None") -> bool:
    """True when ``signals`` was marked as an ad/sponsored/promoted item."""
    if signals is None:
        return False
    return any(str(h).casefold().startswith("ad:") for h in signals.hints)


@dataclass(frozen=True)
class NicheSignals:
    """All readable creator, audio, search-pill, caption, and optional OCR signals from one item."""

    handles: tuple[str, ...] = ()
    display_name: str = ""
    audio: str = ""
    search_topic: str = ""
    caption: str = ""
    extra: tuple[str, ...] = ()
    ocr_text: str = ""
    hints: tuple[str, ...] = ()
    landscape: bool = False
    truncated: bool = False
    audio_owned: bool = False

    @property
    def primary_handle(self) -> str:
        return self.handles[0] if self.handles else ""

    @property
    def text(self) -> str:
        parts = dedupe_signal_texts(
            [
                *self.handles,
                self.display_name,
                self.audio if self.audio_owned else "",
                self.search_topic,
                self.caption,
                *self.extra,
            ]
        )
        return " ".join(parts)


def build_niche_signals(
    *,
    handles: list[str] | tuple[str, ...] = (),
    display_name: str = "",
    audio: str = "",
    search_topic: str = "",
    caption: str = "",
    extra: list[str] | tuple[str, ...] = (),
    ocr_text: str = "",
    hints: list[str] | tuple[str, ...] = (),
    landscape: bool = False,
    truncated: bool = False,
    audio_owned: bool | None = None,
) -> NicheSignals:
    """Construct a cleaned, deduplicated :class:`NicheSignals` from browser DOM or phone metadata."""
    clean_handles = dedupe_signal_texts(list(handles))
    clean_display = clean_signal_text(display_name)
    clean_audio = clean_signal_text(audio)
    owned = (
        bool(audio_owned)
        if audio_owned is not None
        else (is_audio_owned_by_creator(clean_audio, clean_handles, clean_display) if clean_audio else False)
    )
    hint_list = list(hints)
    if clean_audio and not owned:
        hint_list.append(f"audio:{clean_audio}")
    return NicheSignals(
        handles=clean_handles,
        display_name=clean_display,
        audio=clean_audio,
        search_topic=clean_signal_text(search_topic),
        caption=clean_signal_text(caption),
        extra=dedupe_signal_texts(list(extra)),
        ocr_text=clean_signal_text(ocr_text),
        hints=dedupe_signal_texts(hint_list),
        landscape=bool(landscape),
        truncated=bool(truncated),
        audio_owned=owned,
    )


def merge_niche_signals(base: NicheSignals, newer: NicheSignals) -> NicheSignals:
    """Merge two reads of the same feed item (preserving audio/handles across caption expand or settle)."""
    base_cap = clean_signal_text(base.caption)
    new_cap = clean_signal_text(newer.caption)
    if len(new_cap) > len(base_cap):
        caption = new_cap
        truncated = newer.truncated
    elif len(base_cap) > len(new_cap):
        caption = base_cap
        truncated = base.truncated and newer.truncated
    else:
        caption = new_cap or base_cap
        truncated = base.truncated and newer.truncated

    display_name = (
        newer.display_name
        if len(newer.display_name) > len(base.display_name)
        else (base.display_name or newer.display_name)
    )
    audio = " ".join(dedupe_signal_texts([base.audio, newer.audio]))
    audio_owned = bool(audio) and (not base.audio or base.audio_owned) and (not newer.audio or newer.audio_owned)
    search_topic = " ".join(dedupe_signal_texts([base.search_topic, newer.search_topic]))
    ocr_text = " ".join(dedupe_signal_texts([base.ocr_text, newer.ocr_text]))
    return NicheSignals(
        handles=dedupe_signal_texts([*base.handles, *newer.handles]),
        display_name=display_name,
        audio=audio,
        search_topic=search_topic,
        caption=caption,
        extra=dedupe_signal_texts([*base.extra, *newer.extra]),
        ocr_text=ocr_text,
        hints=dedupe_signal_texts([*base.hints, *newer.hints]),
        landscape=base.landscape or newer.landscape,
        truncated=truncated,
        audio_owned=audio_owned,
    )


# ---------------------------------------------------------------------------
# Brand creator lists, compound/fan-page rules, co-occurrence, and OCR fuzzy
# ---------------------------------------------------------------------------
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
        "fan_pages": [
            {"name": "Momenzu", "handle": "momenzuvt"},
            {"name": "PebbleSonaa", "handle": "pebblesonaa"},
            {"name": "SimpostingCh", "handle": "simpostingch"},
            {"name": "Takopon Clips", "handle": "takoponclips"},
            {"name": "Kowkarot", "handle": "Kowkarot"},
            {"name": "Sushi Clips", "handle": "SushiHololiveClips"},
            {"name": "Vtube Tengoku", "handle": "VTengoku"},
            {"name": "Ahoy VTuber", "handle": "AhoyVTuber"},
            {"name": "Sashimi Clips", "handle": "SashimiClips"},
        ],
        "related": [
            {"name": "hololive", "handle": ""},
            {"name": "NIJISANJI", "handle": ""},
        ],
        "keywords": (
            # Original baseline terms (never bare 'holo': collides with holo nails/foil/chrome)
            "vtuber", "vtubers", "hololive", "nijisanji", "vtuber debut", "vtuber clips",
            # EN/ID/JP unambiguous VTuber terms (never bare '切り抜き')
            "vtubing", "envtuber", "jpvtuber", "idvtuber",
            "holostars", "holomem", "holomems", "holomyth", "holoadvent", "holojustice",
            "holopromise", "holocouncil", "holocure", "hologra", "holofes", "holoexpo",
            "holox", "holoro", "holoen", "holojp", "holoid", "holotori",
            "hololive production", "hololive english", "hololive indonesia",
            "hololive gamers", "hololive dev_is", "hololive regloss", "hololive flow glow",
            "nijien", "nijijp", "vshojo", "phase connect", "phaseconnect", "vspo", "neoporte",
            "kronies",
            "ホロライブ", "ホロスタ", "ホロスターズ", "ホロメン", "ホロぐら", "ホロライブ切り抜き",
            "にじさんじ", "にじさんじ切り抜き", "ぶいすぽ", "ぶいすぽっ", "ぶいすぽ切り抜き",
            "ネオポルテ", "ブイチューバー", "バーチャルyoutuber", "vチューバー",
            "vtuber切り抜き", "vチューバー切り抜き", "ホロ切り抜き",
            # Hololive JP Gen 0-6 & Gamers (full names EN/JP + unambiguous nicknames)
            "tokino sora", "ときのそら", "robocosan", "ロボ子さん",
            "sakura miko", "さくらみこ", "hoshimachi suisei", "星街すいせい", "azki",
            "aki rosenthal", "アキ・ローゼンタール", "akai haato", "赤井はあと", "haachama", "はあちゃま",
            "shirakami fubuki", "白上フブキ", "natsuiro matsuri", "夏色まつり",
            "nakiri ayame", "百鬼あやめ", "yuzuki choco", "癒月ちょこ", "oozora subaru", "大空スバル",
            "ookami mio", "大神ミオ", "nekomata okayu", "okayu nekomata", "猫又おかゆ",
            "inugami korone", "korone inugami", "戌神ころね",
            "usada pekora", "兎田ぺこら", "pekora",
            "shiranui flare", "不知火フレア", "shirogane noel", "白銀ノエル",
            "houshou marine", "宝鐘マリン",
            "tsunomaki watame", "角巻わため", "tokoyami towa", "常闇トワ", "himemori luna", "姫森ルーナ",
            "kiryu coco", "桐生ココ", "amane kanata", "天音かなた",
            "yukihana lamy", "雪花ラミィ", "momosuzu nene", "桃鈴ねね",
            "shishiro botan", "獅白ぼたん", "omaru polka", "尾丸ポルカ",
            "laplus darknesss", "la+ darknesss", "ラプラス・ダークネス",
            "takane lui", "鷹嶺ルイ", "hakui koyori", "博衣こより",
            "sakamata chloe", "沙花叉クロヱ", "kazama iroha", "風真いろは",
            "murasaki shion", "紫咲シオン", "minato aqua", "湊あくあ",
            # Hololive DEV_IS (ReGLOSS, FLOW GLOW, ASOBI☆MAWARI-TAI!)
            "otonose kanade", "音乃瀬奏", "音乃濑奏",
            "ichijou ririka", "一条莉々華", "juufuutei raden", "儒烏風亭らでん", "todoroki hajime", "轟はじめ",
            "isaki riona", "響咲リオナ", "koganei niko", "虎金妃笑虎",
            "mizumiya su", "水宮枢", "rindo chihaya", "輪堂千速", "kikirara vivi", "綺々羅々ヴィヴィ",
            "suzuna tsuzuri", "鈴鳴つづり", "hyakuto kyoko", "百灯キョーコ",
            "achichi mela", "熱千めら", "sorashina sopia", "宙科そぴあ",
            # Hololive ID
            "ayunda risu", "アユンダ・リス", "moona hoshinova", "ムーナ・ホシノヴァ",
            "airani iofifteen", "アイラニ・イオフィフティーン",
            "kureiji ollie", "クレイジー・オリー", "anya melfissa", "アーニャ・メルフィッサ",
            "pavolia reine", "パヴォリア・レイネ",
            "vestia zeta", "ベスティア・ゼータ", "kaela kovalskia", "カエラ・コヴァルスキア",
            "kobo kanaeru", "こぼ・かなえる",
            # Hololive EN (Myth, Council/Promise, Advent, Justice)
            "mori calliope", "森カリオペ", "takanashi kiara", "小鳥遊キアラ",
            "ninomae ina'nis", "ninomae inanis", "一伊那尓栖",
            "gawr gura", "がうる・ぐら", "watson amelia", "ワトソン・アメリア",
            "ouro kronii", "オーロ・クロニー", "kronii",
            "hakos baelz", "ハコス・ベールズ", "baelz",
            "nanashi mumei", "七詩ムメイ", "ceres fauna", "セレス・ファウナ",
            "shiori novella", "シオリ・ノヴェラ",
            "koseki bijou", "古石ビジュー", "biboo",
            "nerissa ravencroft", "ネリッサ・レイヴンクロフト",
            "fuwawa abyssgard", "フワワ・アビスガード",
            "mococo abyssgard", "モココ・アビスガード",
            "fuwamoco", "fuwawa", "mococo",
            "elizabeth rose bloodflame", "エリザベス・ローズ・ブラッドフレイム",
            "gigi murin", "ジジ・ムリン", "cecilia immergreen", "セシリア・イマーグリーン",
            "raora panthera", "ラオーラ・パンテーラ", "raora",
            # Nijisanji, major indie VTubers, duos, and unique official handles
            "chibidoki", "ironmouse", "dokibird", "zentreya", "filian", "shylily", "bipsquamp",
            "neuro-sama", "neurosama", "henya the genius", "kson", "mikeneko",
            "vox akuma", "luca kaneshiro", "ike eveland", "shu yamino", "mysta rias",
            "elira pendora", "pomu rainpuff", "finana ryugu", "selen tatsuki", "scarle yonaguni",
            "pekomiko", "okakoro", "takamori", "baerys", "kronmei", "autofister",
            "oll13k", "fbkfoxhololive", "lizrose_holoen",
        ),
        "compound_roots": (
            "vtuber", "vtubing", "hololive", "nijisanji", "holostars", "vshojo",
            "phaseconnect", "holocure", "fuwamoco", "fuwawa", "mococo", "pekora",
            "kronii", "biboo", "chibidoki", "ironmouse", "dokibird", "zentreya",
            "shylily", "haachama", "mikeneko", "bipsquamp",
            "kosekibijou", "moricalliope", "gawrgura", "ourokronii", "hakosbaelz",
            "takanashikiara", "ninomaeinanis", "shiorinovella", "nerissaravencroft",
            "elizabethrosebloodflame", "erbloodflame", "gigimurin", "ceciliaimmergreen", "raorapanthera",
            "kobokanaeru", "kureijiollie", "vestiazeta", "kaelakovalskia", "moonahoshinova",
            "ayundarisu", "airaniiofifteen", "pavoliareine", "anyamelfissa",
            "hoshimachisuisei", "usadapekora", "houshoumarine", "sakuramiko",
            "shirakamifubuki", "nekomataokayu", "inugamikorone", "sakamatachloe",
            "robocosan", "momosuzunene", "oozorasubaru", "hakuikoyori", "takanelui",
            "kazamairoha", "yukihanalamy", "shishirobotan", "omarupolka",
            "tsunomakiwatame", "tokoyamitowa", "himemoriluna", "nakiriayame",
            "ookamimio", "tokinosora", "suzunatsuzuri", "rindochihaya", "otonosekanade",
            "juufuuteiraden", "kikiraravivi", "isakiriona", "koganeiniko", "mizumiyasu",
            "ichijouririka", "todorokihajime", "momenzuvt", "pebblesonaa", "simpostingch",
            "hiodoshiao", "tsukumosana", "samekosaba", "niminightmare", "dooby3d",
            "mintfantome", "v4mirai", "pipkinpippa", "rinpenrose",
            "shigureui", "kizunaai", "vedal987", "holoflowglow", "holodevis", "irysholoen",
        ),
        "fan_handle_patterns": (
            r"(?<![a-z0-9])holo(?:clips?|shorts?|shortclips?|fans?|live|stars?|mems?|memes?|cure|fes|expo|myth|advent|justice|promise|council|gamers|regloss|flowglow|devis|earth|tori|daily|moments?|news|edits?|subs?|highlights?)[a-z0-9]*",
            r"(?<![a-z0-9])holocuts?(?![a-z])",
            r"(?<![a-z0-9])hologra(?![a-z])",
            r"holo(?:en|jp|id|pro|prod|x|ch|tl)(?:clips?|fans?|official|vt)?[0-9]*$",
            r"(?<![a-z0-9])niji(?:clips?|shorts?|fans?|sanji|live|daily|moments?|news|edits?|subs?|highlights?)[a-z0-9]*",
            r"(?<![a-z0-9])nijicuts?(?![a-z])",
            r"niji(?:en|jp|id|tl)(?:clips?|fans?|official|vt)?[0-9]*$",
        ),
        "cooccur_groups": (
            {
                "anchors": (
                    "gura", "irys", "kronii", "baelz", "mumei", "shiori", "biboo",
                    "nerissa", "fuwawa", "mococo", "raora", "bloodflame", "calliope", "murin",
                ),
                "members": ("ina", "kiara", "calli", "fauna", "bijou", "gigi", "cecilia"),
            },
            {
                "anchors": ("kobo", "kaela", "iofi", "moona"),
                "members": ("risu", "ollie", "zeta"),
            },
            {
                "anchors": (
                    "pekora", "suisei", "okayu", "korone", "watame", "towa", "lamy",
                    "laplus", "koyori", "iroha", "haachama", "raden", "chihaya",
                    "tsuzuri", "roboco", "kanata", "ririka",
                ),
                "members": ("miko", "fubuki", "mio", "botan", "polka", "ayame", "shion", "nene", "kanade", "hajime", "riona"),
            },
        ),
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
_OCR_FUZZY_ROOT_MIN = 5
_OCR_AUTO_ROOT_MIN = 8
_OCR_CONFUSABLE_ROOTS: tuple[str, ...] = (
    "hololive", "vtuber", "vtubers", "nijisanji", "biboo", "pekora", "kronii",
    "fuwawa", "mococo", "fuwamoco", "baelz", "raora", "chibidoki", "ironmouse",
    "dokibird", "robocosan", "bipsquamp",
)
_CAMEL_SPLIT_ALLOWED_SHORT: frozenset[str] = frozenset(
    {"biboo", "raora", "baelz", "pekora", "kronii", "fuwawa", "mococo"}
)
_PLATFORM_ALIASES: dict[str, str] = {
    "ig": "instagram",
    "instagram": "instagram",
    "tt": "tiktok",
    "tiktok": "tiktok",
    "yt": "youtube",
    "youtube": "youtube",
}


def is_off_limits_brand(brand: str) -> bool:
    """True when ``brand`` refers to an off-limits brand (e.g. GTA 6 Clips)."""
    norm = normalize_niche_text(strip_bidi(brand or ""))
    if not norm:
        return False
    spaced = re.sub(r"[^a-z0-9]+", " ", norm).strip()
    compact = spaced.replace(" ", "")
    if not compact:
        return False
    if compact in OFF_LIMITS_BRANDS:
        return True
    if len(compact) >= 8 and any(
        b.startswith(compact) or compact.startswith(b[:8]) for b in OFF_LIMITS_BRANDS
    ):
        return True
    return any(tok in spaced or tok in compact for tok in _OFF_LIMITS_NAMES)


def is_vtubers_brand(brand: str) -> bool:
    """True only for the vtubers test brand id (full 32-hex id or its 8-hex key)."""
    raw = (brand or "").strip().lower()
    return raw in (VTUBERS_BRAND_ID, VTUBERS_BRAND_ID[:8])


def _auto_compound_roots(entry: dict[str, Any]) -> list[str]:
    """Combine explicit ``compound_roots`` with glued ASCII multi-word keywords (len >= 8) for opt-in brands."""
    explicit = [str(r).lower() for r in (entry.get("compound_roots") or ()) if str(r)]
    if not explicit:
        return []
    roots = list(explicit)
    seen = set(roots)
    for kw in entry.get("keywords") or ():
        s = str(kw or "").strip().lower()
        if " " not in s:
            continue
        glued = re.sub(r"[^a-z0-9]", "", s)
        if len(glued) >= _OCR_AUTO_ROOT_MIN and glued.isascii() and glued not in seen:
            seen.add(glued)
            roots.append(glued)
    return roots


def _levenshtein_le_one(a: str, b: str) -> bool:
    """True when strings ``a`` and ``b`` are within Levenshtein edit distance <= 1."""
    if a == b:
        return True
    la, lb = len(a), len(b)
    if abs(la - lb) > 1:
        return False
    if la == lb:
        diffs = 0
        for ca, cb in zip(a, b):
            if ca != cb:
                diffs += 1
                if diffs > 1:
                    return False
        return True
    short, long = (a, b) if la < lb else (b, a)
    i = j = diffs = 0
    while i < len(short) and j < len(long):
        if short[i] == long[j]:
            i += 1
            j += 1
        else:
            diffs += 1
            if diffs > 1:
                return False
            j += 1
    return True


_OCR_THIN_DROP_CHARS = frozenset("litr")
_COOCCUR_GENERIC_ONLY = frozenset({
    "ina", "kiara", "calli", "fauna", "bijou", "gigi", "cecilia",
    "risu", "ollie", "zeta",
    "miko", "fubuki", "mio", "botan", "polka", "ayame", "shion", "nene", "kanade", "hajime", "riona",
})
_BRAND_REFRESH_HOOK: Any = None


def register_brand_refresh(hook: Any) -> None:
    """Register an optional zero-argument callback that refreshes ``BRANDS`` in place (e.g. from brand files)."""
    global _BRAND_REFRESH_HOOK
    _BRAND_REFRESH_HOOK = hook


def _ocr_thin_char_drop(glued: str, root: str) -> bool:
    """True when ``glued`` equals ``root`` with exactly one dropped thin OCR glyph (l/i/t/r)."""
    if len(glued) + 1 != len(root):
        return False
    dropped = ""
    i = j = 0
    while i < len(glued) and j < len(root):
        if glued[i] == root[j]:
            i += 1
            j += 1
        elif not dropped:
            dropped = root[j]
            j += 1
        else:
            return False
    if not dropped:
        dropped = root[-1]
    return dropped in _OCR_THIN_DROP_CHARS


def _ocr_skeleton(token: str) -> str:
    """Collapse sans-serif OCR lookalikes (I/l/1/| -> i, 0 -> o, $ -> s) for >=8-char root checks."""
    return (
        token.replace("0", "o")
        .replace("|", "i")
        .replace("1", "i")
        .replace("l", "i")
        .replace("$", "s")
    )


def _ocr_fuzzy_hit(ocr_text: str, entry: dict[str, Any]) -> str:
    """Match unambiguous niche roots inside OCR text tolerant of common OCR confusions and 1-char thin drops."""
    cleaned = _INVISIBLE_RE.sub("", unicodedata.normalize("NFKC", ocr_text or ""))
    if not cleaned:
        return ""
    explicit_ocr = entry.get("ocr_confusable_roots")
    if explicit_ocr:
        roots = [str(r).lower() for r in explicit_ocr if len(str(r)) >= _OCR_FUZZY_ROOT_MIN]
    elif entry.get("compound_roots") is None and "vtuber" not in (entry.get("keywords") or ()):
        roots = []
    else:
        roots = [r for r in _OCR_CONFUSABLE_ROOTS if len(r) >= _OCR_FUZZY_ROOT_MIN]
    auto_roots = [r for r in _auto_compound_roots(entry) if len(r) >= _OCR_AUTO_ROOT_MIN]
    check_roots = list(dict.fromkeys([*roots, *auto_roots]))
    if not check_roots:
        return ""
    long_roots = [r for r in check_roots if len(r) >= _OCR_AUTO_ROOT_MIN]
    long_skeletons = [(r, _ocr_skeleton(r)) for r in long_roots]

    raw_words = re.findall(r"[a-z0-9|$_.]+", f"{cleaned} {split_camel_text(cleaned)}".lower())
    for raw in raw_words:
        glued = raw.replace("_", "").replace(".", "")
        if len(glued) < _OCR_FUZZY_ROOT_MIN:
            continue
        if any(ch in glued for ch in ("0", "1", "|", "$")):
            variants = {
                glued.replace("0", "o").replace("|", "l").replace("$", "s").replace("1", "i"),
                glued.replace("0", "o").replace("|", "l").replace("$", "s").replace("1", "l"),
            }
            for variant in variants:
                for root in check_roots:
                    if root == variant or (len(root) >= 6 and root in variant):
                        return f"fuzzy:{root}"
        if len(glued) < _OCR_AUTO_ROOT_MIN - 1:
            continue
        skel = _ocr_skeleton(glued)
        for root, rskel in long_skeletons:
            if skel == rskel or (len(root) >= 9 and rskel in skel):
                return f"fuzzy:{root}"
        if "d" in glued or "rn" in glued or "vv" in glued:
            lig_variants: set[str] = set()
            if "d" in glued:
                lig_variants.add(glued.replace("d", "ol", 1))
                lig_variants.add(glued.replace("d", "lo", 1))
            if "rn" in glued:
                lig_variants.add(glued.replace("rn", "m"))
            if "vv" in glued:
                lig_variants.add(glued.replace("vv", "w"))
            for lv in lig_variants:
                lv_skel = _ocr_skeleton(lv)
                for root, rskel in long_skeletons:
                    if lv == root or lv_skel == rskel:
                        return f"fuzzy:{root}"
        for root in long_roots:
            if _ocr_thin_char_drop(glued, root):
                return f"fuzzy:{root}"
    return ""


def brand_entry(brand: str) -> dict[str, Any] | None:
    """Find a brand by full id, 8-hex key, or a known name (case-insensitive). Off-limits brands -> None."""
    raw = (brand or "").strip().lower()
    if not raw or is_off_limits_brand(raw):
        return None
    if _BRAND_REFRESH_HOOK is not None:
        _BRAND_REFRESH_HOOK()
    if raw in BRANDS:
        return BRANDS[raw]
    if re.fullmatch(r"[0-9a-f]{32}", raw) and raw[:8] in BRANDS:
        return BRANDS[raw[:8]]
    for entry in BRANDS.values():
        if raw in entry["names"]:
            return entry
    return None


_brand_entry = brand_entry


def known_brand(brand: str) -> bool:
    return brand_entry(brand) is not None


def niche_terms(brand: str, extra_keywords: Any = None) -> set[str]:
    """Words and phrases that mark a clip as niche for ``brand``.

    Known brand: its creators + keywords + ``extra_keywords``, minus generic gaming words unless the
    brand is a gaming brand.  Off-limits brands always return ``set()``.  Unknown brand: ``extra_keywords``.
    """
    if is_off_limits_brand(brand):
        return set()
    extra = {" ".join(str(k).lower().split()) for k in (extra_keywords or []) if str(k).strip()}
    entry = brand_entry(brand)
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


def _seed_handle_set(entry: dict[str, Any]) -> set[str]:
    plat_map = entry.get("platform_seeds") or {}
    handles: set[str] = set()
    for seeds in plat_map.values():
        for seed in seeds:
            for raw in (
                seed.get("handle"),
                *(seed.get("alternate_handles") or ()),
                *(seed.get("legacy_alternate_handles") or ()),
            ):
                clean = norm_handle(str(raw or ""))
                if clean:
                    handles.add(clean)
    return handles


def _fan_page_hit_reason(text: str, entry: dict[str, Any]) -> str:
    handles = [norm_handle(c.get("handle") or "") for c in [entry["main"], *entry["fan_pages"]]]
    tokens = [h for h in handles if len(h) >= _FAN_TOKEN_MIN]
    roots = _auto_compound_roots(entry)
    patterns = [re.compile(p, re.I) for p in (entry.get("fan_handle_patterns") or ())]
    if not tokens and not roots and not patterns:
        return ""
    cleaned = _INVISIBLE_RE.sub("", unicodedata.normalize("NFKC", text or ""))
    words = re.findall(r"[a-z0-9_.]+", cleaned.lower())
    for w in words:
        glued = w.replace("_", "").replace(".", "")
        for tok in tokens:
            if tok in glued:
                return f"fan:{tok}"
        for root in roots:
            if root in glued:
                return f"compound:{root}"
        parts = [p for p in re.split(r"[_.]+", w) if p]
        for pat in patterns:
            if pat.search(glued) or any(pat.search(part) for part in parts):
                return f"fan_handle:{w}"
    return ""


def _fan_page_hit(text: str, entry: dict[str, Any]) -> bool:
    return bool(_fan_page_hit_reason(text, entry))


def _cooccur_hit(text: str, entry: dict[str, Any]) -> str:
    groups = entry.get("cooccur_groups") or ()
    if not groups:
        return ""
    words = set(re.findall(r"[a-z0-9]+", normalize_niche_text(text)))
    if not words:
        return ""
    for group in groups:
        if isinstance(group, dict):
            anchors = set(group.get("anchors") or ())
            members = anchors | set(group.get("members") or ())
            if not (words & anchors):
                continue
            hits = sorted(words & members)
            if len(hits) >= 2:
                return f"cooccur:{'+'.join(hits[:3])}"
        else:
            hits = sorted(words & set(group))
            if len(hits) >= 2 and any(h not in _COOCCUR_GENERIC_ONLY for h in hits):
                return f"cooccur:{'+'.join(hits[:3])}"
    return ""


def _camel_safe_terms(terms: set[str]) -> set[str]:
    """Terms safe to match after splitting CamelCase (blocks short generic words like holo/speed/timmy)."""
    out: set[str] = set()
    for t in terms:
        nt = normalize_niche_text(t)
        if not nt:
            continue
        if " " in nt or len(nt) >= 6 or nt in _CAMEL_SPLIT_ALLOWED_SHORT or not nt.isascii():
            out.add(t)
    return out


def _match_text_static(
    search_text: str,
    entry: dict[str, Any] | None,
    terms: set[str],
) -> str:
    """Evaluate ``search_text`` (plus guarded camelCase-split form for compound-enabled brands) against static rules."""
    if not (search_text or "").strip():
        return ""
    allow_camel = bool(entry is not None and entry.get("compound_roots"))
    camel_split = split_camel_text(search_text) if allow_camel else search_text
    has_camel = allow_camel and camel_split != search_text
    if entry is not None:
        if (fan_reason := _fan_page_hit_reason(search_text, entry)):
            return fan_reason
        if has_camel and (fan_reason := _fan_page_hit_reason(camel_split, entry)):
            return fan_reason
    if terms:
        if (kw := niche_match(search_text, terms)):
            return f"kw:{kw}"
        if has_camel:
            safe_terms = _camel_safe_terms(terms)
            if safe_terms and (kw := niche_match(camel_split, safe_terms)):
                return f"kw:{kw}"
    if entry is not None:
        if (co_reason := _cooccur_hit(search_text, entry)):
            return co_reason
        if has_camel and (co_reason := _cooccur_hit(camel_split, entry)):
            return co_reason
    return ""


def niche_reason(
    text: str,
    brand: str,
    extra_keywords: Any = None,
    *,
    creator_handle: str = "",
    learned_handles: set[str] | frozenset[str] | None = None,
    ocr_text: str = "",
) -> str:
    """Return a concise match reason when ``text`` belongs to ``brand``'s niche, else empty string."""
    if is_off_limits_brand(brand):
        return ""
    if not (text or "").strip() and not (creator_handle or "").strip() and not (ocr_text or "").strip():
        return ""
    entry = brand_entry(brand)
    clean_creator = norm_handle(creator_handle)
    if entry is not None and clean_creator and clean_creator in _seed_handle_set(entry):
        return f"seed_handle:{clean_creator}"
    search_text = f"{creator_handle} {text}".strip() if creator_handle else (text or "")
    terms = niche_terms(brand, extra_keywords)
    if (static_reason := _match_text_static(search_text, entry, terms)):
        return static_reason
    if learned_handles and clean_creator:
        norm_learned = {norm_handle(h) for h in learned_handles if norm_handle(h)}
        if clean_creator in norm_learned:
            return f"learned:{clean_creator}"
    clean_ocr = (ocr_text or "").strip()
    if clean_ocr:
        if (ocr_static := _match_text_static(clean_ocr, entry, terms)):
            return f"ocr:{ocr_static}"
        if entry is not None and (ocr_fuzzy := _ocr_fuzzy_hit(clean_ocr, entry)):
            return f"ocr:{ocr_fuzzy}"
    return ""


def is_niche(
    text: str,
    brand: str,
    extra_keywords: Any = None,
    *,
    creator_handle: str = "",
    learned_handles: set[str] | frozenset[str] | None = None,
    ocr_text: str = "",
) -> bool:
    """True when a clip's caption + creator ``text`` belongs to ``brand``'s niche (empty text -> False)."""
    return bool(
        niche_reason(
            text,
            brand,
            extra_keywords,
            creator_handle=creator_handle,
            learned_handles=learned_handles,
            ocr_text=ocr_text,
        )
    )


def niche_kind(
    text: str,
    brand: str,
    extra_keywords: Any = None,
    *,
    off_owed: int = 0,
    creator_handle: str = "",
    learned_handles: set[str] | frozenset[str] | None = None,
    ocr_text: str = "",
) -> str:
    """``niche`` | ``off`` | ``owed`` | ``unknown`` for one clip."""
    if not (text or "").strip() and not (creator_handle or "").strip() and not (ocr_text or "").strip():
        return KIND_UNKNOWN
    if is_niche(
        text,
        brand,
        extra_keywords,
        creator_handle=creator_handle,
        learned_handles=learned_handles,
        ocr_text=ocr_text,
    ):
        return KIND_NICHE
    if not known_brand(brand) and not niche_terms(brand, extra_keywords):
        return KIND_UNKNOWN
    return KIND_OWED if off_owed > 0 else KIND_OFF


def seed_creators(brand: str, *, platform: str = "") -> list[dict[str, Any]]:
    """Seed creators for seed-and-steer search: optional platform seeds, then main, fan pages, and related."""
    entry = brand_entry(brand)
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


def seed_queries(brand: str, *, platform: str = "") -> list[str]:
    """Creator NAMES to search first (names work, multi-word phrases often return no results)."""
    seen: set[str] = set()
    out: list[str] = []
    for c in seed_creators(brand, platform=platform):
        name = c["name"].strip()
        if name and name.lower() not in seen:
            seen.add(name.lower())
            out.append(name)
    return out


def platform_seed_allowlist(brand: str, platform: str) -> dict[str, dict[str, Any]]:
    """Return the platform's seed identities, indexed by normalized handle."""
    entry = brand_entry(brand)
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
            allowed.setdefault(
                norm_handle(raw),
                {
                    "name": seed["name"],
                    "handle": raw,
                    "verified_title": "",
                    "role": seed.get("role", "related"),
                },
            )
    return allowed


# ---------------------------------------------------------------------------
# Reviewable auto-learned creators (3+ distinct statically matched clips)
# ---------------------------------------------------------------------------
_MIN_HANDLE_LEN = 3
_MAX_SAMPLE_CAPTIONS = 5


def _norm_platform(platform: str) -> str:
    raw = (platform or "").strip().lower()
    return _PLATFORM_ALIASES.get(raw, raw)


def _learned_brand_key(brand: str) -> str:
    raw = (brand or "").strip().lower()
    if re.fullmatch(r"[0-9a-f]{32}", raw):
        return raw[:8]
    return raw


def _empty_learned_store() -> dict[str, Any]:
    return {"version": 1, "brands": {}}


_LEARNED_LOCKS_GUARD = threading.Lock()
_LEARNED_THREAD_LOCKS: dict[str, threading.Lock] = {}


def _thread_lock_for(path: Path) -> threading.Lock:
    key = str(path.resolve())
    with _LEARNED_LOCKS_GUARD:
        lock = _LEARNED_THREAD_LOCKS.get(key)
        if lock is None:
            lock = threading.Lock()
            _LEARNED_THREAD_LOCKS[key] = lock
        return lock


@contextlib.contextmanager
def _learned_store_lock(path: Path, timeout_s: float = 5.0) -> Iterator[None]:
    """Serialize read-modify-write of ``learned_creators.json`` across threads and processes."""
    tlock = _thread_lock_for(path)
    if not tlock.acquire(timeout=timeout_s):
        raise TimeoutError(f"timed out waiting for thread lock on {path}")
    fh = None
    locked = False
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        lock_path = path.with_name(f"{path.name}.lock")
        fh = open(lock_path, "a+b")
        if fh.tell() == 0:
            fh.write(b"\0")
            fh.flush()
        deadline = time.monotonic() + timeout_s
        while True:
            try:
                fh.seek(0)
                if os.name == "nt":
                    msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                locked = True
                break
            except OSError:
                if time.monotonic() >= deadline:
                    raise TimeoutError(f"timed out waiting for file lock {lock_path}")
                time.sleep(0.02)
        yield
    finally:
        if fh is not None:
            if locked:
                try:
                    fh.seek(0)
                    if os.name == "nt":
                        msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
                    else:
                        fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
                except OSError:
                    pass
            try:
                fh.close()
            except OSError:
                pass
        tlock.release()


def _read_learned_store(path: Path, *, strict: bool = False) -> dict[str, Any] | None:
    if not path.is_file():
        return _empty_learned_store()
    logger = logging.getLogger("robotapp")
    try:
        parsed = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        logger.warning("learned_creators: unreadable/corrupt %s (%s); refusing to overwrite", path, type(exc).__name__)
        return None if strict else _empty_learned_store()
    if not isinstance(parsed, dict):
        logger.warning("learned_creators: invalid store structure in %s; refusing to overwrite", path)
        return None if strict else _empty_learned_store()
    brands = parsed.get("brands")
    if not isinstance(brands, dict):
        logger.warning("learned_creators: invalid brands bucket in %s; refusing to overwrite", path)
        return None if strict else _empty_learned_store()
    raw_ver = parsed.get("version")
    if isinstance(raw_ver, bool):
        logger.warning("learned_creators: invalid store version in %s; refusing to overwrite", path)
        return None if strict else _empty_learned_store()
    try:
        version = int(raw_ver or 1)
    except (ValueError, TypeError):
        logger.warning("learned_creators: invalid store version in %s; refusing to overwrite", path)
        return None if strict else _empty_learned_store()
    return {"version": version, "brands": brands}


def _write_learned_store(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    payload = json.dumps(data, indent=2, ensure_ascii=False) + "\n"
    try:
        tmp.write_text(payload, encoding="utf-8")
        for attempt in range(5):
            try:
                os.replace(tmp, path)
                return
            except PermissionError:
                if attempt >= 4:
                    raise
                time.sleep(0.02 * (attempt + 1))
    finally:
        try:
            if tmp.exists():
                tmp.unlink()
        except OSError:
            pass


def _ensure_brand_bucket(store: dict[str, Any], key: str) -> dict[str, Any]:
    brands = store.setdefault("brands", {})
    bucket = brands.get(key)
    if not isinstance(bucket, dict):
        bucket = {}
        brands[key] = bucket
    for sub in ("approved", "candidates"):
        if not isinstance(bucket.get(sub), dict):
            bucket[sub] = {}
    if not isinstance(bucket.get("rejected"), list):
        bucket["rejected"] = []
    return bucket


def _rejected_set(bucket: dict[str, Any]) -> set[str]:
    out: set[str] = set()
    for raw in bucket.get("rejected") or ():
        h = norm_handle(str(raw))
        if h:
            out.add(h)
    return out


def load_learned_handles(
    brand: str,
    *,
    platform: str = "",
    path: Path,
) -> set[str]:
    """Return normalized approved creator handles for ``brand`` (excluding rejected handles)."""
    key = _learned_brand_key(brand)
    if not key or is_off_limits_brand(key):
        return set()
    store = _read_learned_store(Path(path), strict=False)
    if not store:
        return set()
    bucket = store.get("brands", {}).get(key)
    if not isinstance(bucket, dict):
        return set()
    rejected = _rejected_set(bucket)
    want_plat = _norm_platform(platform) if platform else ""
    out: set[str] = set()
    approved = bucket.get("approved")
    if not isinstance(approved, dict):
        return set()
    for row_key, meta in approved.items():
        if not isinstance(meta, dict):
            continue
        row_plat = _norm_platform(str(meta.get("platform") or row_key.split(":", 1)[0] or ""))
        if want_plat and row_plat != want_plat:
            continue
        handle = norm_handle(str(meta.get("handle") or row_key.split(":", 1)[-1] or ""))
        if len(handle) >= _MIN_HANDLE_LEN and handle not in rejected:
            out.add(handle)
    return out


def observe_matched_clip(
    brand: str,
    platform: str,
    handle: str,
    clip_id: str,
    *,
    caption: str = "",
    own_handles: set[str] | frozenset[str] = frozenset(),
    source: str = "niche_text_match",
    min_clips: int = 3,
    today: str | None = None,
    path: Path,
) -> bool:
    """Record one statically matched clip; promote ``handle`` to approved at ``min_clips`` distinct clips."""
    key = _learned_brand_key(brand)
    norm_plat = _norm_platform(platform)
    clean_handle = norm_handle(handle)
    clean_id = (clip_id or "").strip()
    if (
        not key
        or is_off_limits_brand(key)
        or not norm_plat
        or len(clean_handle) < _MIN_HANDLE_LEN
        or not clean_id
        or clean_handle in {norm_handle(h) for h in own_handles if norm_handle(h)}
    ):
        return False

    target = Path(path)
    date_str = today or datetime.now(WIB).strftime("%Y-%m-%d")
    try:
        need = max(1, int(min_clips))
    except (ValueError, TypeError):
        need = 3
    try:
        with _learned_store_lock(target):
            # Strict read so a transient lock or edit typo never wipes an existing store.
            store = _read_learned_store(target, strict=True)
            if store is None:
                return False
            bucket = _ensure_brand_bucket(store, key)
            if clean_handle in _rejected_set(bucket):
                return False

            entry_key = f"{norm_plat}:{clean_handle}"
            cand = bucket["candidates"].get(entry_key)
            if not isinstance(cand, dict):
                cand = {
                    "handle": clean_handle,
                    "platform": norm_plat,
                    "clip_ids": [],
                    "sample_captions": [],
                    "first_seen": date_str,
                    "last_seen": date_str,
                    "source": source,
                }
            clip_ids = [str(x) for x in (cand.get("clip_ids") or []) if str(x)]
            if clean_id not in clip_ids:
                clip_ids.append(clean_id)
            cand["clip_ids"] = clip_ids
            cand["last_seen"] = date_str
            cand["source"] = source

            clean_cap = " ".join((caption or "").split())[:100]
            samples = [str(s) for s in (cand.get("sample_captions") or []) if str(s)]
            if clean_cap and clean_cap not in samples:
                samples.append(clean_cap)
            cand["sample_captions"] = samples[-_MAX_SAMPLE_CAPTIONS:]
            bucket["candidates"][entry_key] = cand

            promoted_now = False
            if len(clip_ids) >= need:
                existing = bucket["approved"].get(entry_key)
                if not isinstance(existing, dict):
                    promoted_now = True
                    bucket["approved"][entry_key] = {
                        "handle": clean_handle,
                        "platform": norm_plat,
                        "matched_count": len(clip_ids),
                        "promoted_at": date_str,
                        "last_seen": date_str,
                        "source": f"auto:{need}_matched_clips",
                        "review_status": "auto",
                        "sample_captions": cand["sample_captions"],
                    }
                else:
                    try:
                        prev_count = int(existing.get("matched_count") or 0)
                    except (ValueError, TypeError):
                        prev_count = 0
                    existing["matched_count"] = max(prev_count, len(clip_ids))
                    existing["last_seen"] = date_str
                    existing["sample_captions"] = cand["sample_captions"]

            _write_learned_store(target, store)
            return promoted_now
    except (OSError, TimeoutError):
        return False


def observe_static_niche_clip(
    brand: str,
    platform: str,
    *,
    creator: str,
    caption: str = "",
    niche_text: str = "",
    clip_id: str = "",
    extra_keywords: Any = None,
    own_handles: set[str] | frozenset[str] = frozenset(),
    ocr_text: str = "",
    min_clips: int = 3,
    today: str | None = None,
    path: Path,
) -> bool:
    """Record a clip only if it matches static rules (never self-reinforces from learned handles)."""
    clean_creator = norm_handle(creator)
    if not clean_creator:
        return False
    static_reason = niche_reason(
        niche_text or caption,
        brand,
        extra_keywords,
        creator_handle=creator,
        ocr_text=ocr_text,
    )
    if not static_reason:
        return False
    cid = clip_id or stable_target_id(platform, clean_creator, caption)
    if not cid:
        return False
    return observe_matched_clip(
        brand,
        platform,
        clean_creator,
        cid,
        caption=caption,
        own_handles=own_handles,
        source=static_reason,
        min_clips=min_clips,
        today=today,
        path=path,
    )

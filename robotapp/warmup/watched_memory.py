"""Persistent per-brand watched-video memory (5-day no-rewatch window).

Tracks watched videos across YouTube, TikTok, and Instagram by explicit video ID,
normalized ``(creator, title)`` target ID, and cleaned title text so search cards,
profile grid tiles, and swipe-feed items are not re-watched within 5 days.
"""

from __future__ import annotations

import json
import logging
import os
import re
import tempfile
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable, TypeVar

from ..window import WIB
from .plan import norm_handle, stable_target_id
from .search_budget import normalize_app
from .search_plan import _is_off_limits_brand, _quarantine_corrupt_file
from .seed_steer import strip_bidi

log = logging.getLogger("robotapp")

WATCHED_TTL_DAYS = 5
MAX_ENTRIES_PER_BUCKET = 2500
_MIN_EXACT_TITLE_LEN = 10
_MIN_SUBSTR_TITLE_LEN = 14
_MIN_CREATORLESS_SUBSTR_LEN = 20

_T = TypeVar("_T")

_IG_REEL_BY_RE = re.compile(r"^\s*reel\s+by\s+([A-Za-z0-9_.]+)\s*[.:,-]?\s*", re.IGNORECASE)
_YT_PLAY_SUFFIX_RE = re.compile(
    r"(?:\s*[-–—|,]\s*|\s+)(?:play\s+video|play\s+short|shorts)\s*$",
    re.IGNORECASE,
)
_YT_META_SEGMENT_RE = re.compile(
    r"^(?:"
    r"go\s+to\s+channel|"
    r"action\s+menu|"
    r"more\s+options|"
    r"\d+(?:[.,]\d+)?\s*(?:[kmb]|thousand|million|billion)?\s+views?|"
    r"no\s+views?|"
    r"\d+\s+(?:seconds?|minutes?|hours?|days?|weeks?|months?|years?)\s+ago|"
    r"streamed\s+\d+\s+(?:seconds?|minutes?|hours?|days?|weeks?|months?|years?)\s+ago|"
    r"(?:\d+\s+hours?,?\s*)?(?:\d+\s+minutes?,?\s*)?\d+\s+seconds?|"
    r"(?:\d+\s+hours?,?\s*)?\d+\s+minutes?|"
    r"\d{1,2}:\d{2}(?::\d{2})?|"
    r"play\s+(?:video|short)|"
    r"shorts"
    r")$",
    re.IGNORECASE,
)
_TRAILING_DUR_RE = re.compile(r"\s+\b(?:\d{1,2}:)?\d{1,2}:\d{2}\b\s*$")
_TRAILING_MORE_RE = re.compile(
    r"(?:[\u2026.]+\u2060?|\s+)(?:see\s+more|more)(?:\u2060?\s*[|/]\s*(?:see\s+original|translating\.*))?\s*$",
    re.IGNORECASE,
)
_TRAILING_VIEWS_AGE_RE = re.compile(
    r"(?:\s*[·•|-]\s*|\s+)(?:\d+(?:\.\d+)?\s*[kmb]?\s+views?|\d+\s+(?:sec|min|hour|day|week|month|year)s?\s+ago).*$",
    re.IGNORECASE,
)


def _brand_key(brand: str) -> str:
    raw = (brand or "").strip().lower()
    if re.fullmatch(r"[0-9a-f]{32}", raw):
        return raw[:8]
    return " ".join(raw.split())


def _as_wib(now: datetime | None) -> datetime:
    if now is None:
        return datetime.now(WIB)
    if now.tzinfo is None:
        return now.replace(tzinfo=WIB)
    return now.astimezone(WIB)


def _parse_ts(raw: Any) -> datetime | None:
    if not isinstance(raw, str) or not raw.strip():
        return None
    try:
        dt = datetime.fromisoformat(raw.strip())
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=WIB)
    return dt.astimezone(WIB)


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.replace(tmp_name, path)
    finally:
        if os.path.exists(tmp_name):
            try:
                os.unlink(tmp_name)
            except OSError:
                pass


def strip_youtube_card_metadata(card_label: str) -> tuple[str, str]:
    """Strip trailing YouTube metadata segments from the right, preserving hyphenated titles and casing."""
    text = " ".join(strip_bidi(card_label or "").replace("\xa0", " ").split()).strip()
    if not text:
        return "", ""

    creator_hint = ""
    m_ig = _IG_REEL_BY_RE.match(text)
    if m_ig:
        creator_hint = norm_handle(m_ig.group(1).rstrip("."))
        text = text[m_ig.end() :].strip()

    text = _YT_PLAY_SUFFIX_RE.sub("", text).strip()
    if " - " in text:
        segments = [seg.strip() for seg in text.split(" - ") if seg.strip()]
        end = len(segments)
        stripped_meta = False
        while end > 1:
            seg = segments[end - 1]
            low = seg.casefold()
            if _YT_META_SEGMENT_RE.match(low):
                end -= 1
                stripped_meta = True
                continue
            if low.startswith("go to channel "):
                if not creator_hint:
                    creator_hint = norm_handle(seg[len("go to channel ") :])
                end -= 1
                stripped_meta = True
                continue
            if low == "go to channel":
                end -= 1
                stripped_meta = True
                continue
            if end >= 2 and segments[end - 2].casefold() == "go to channel":
                if not creator_hint:
                    creator_hint = norm_handle(seg)
                end -= 2
                stripped_meta = True
                continue
            if end >= 2 and segments[end - 2].casefold().startswith("go to channel "):
                prev_creator = norm_handle(segments[end - 2][len("go to channel ") :])
                if prev_creator and norm_handle(seg) == prev_creator:
                    if not creator_hint:
                        creator_hint = prev_creator
                    end -= 2
                    stripped_meta = True
                    continue
            if stripped_meta and end >= 2 and _YT_META_SEGMENT_RE.match(segments[end - 2].casefold()):
                if not creator_hint:
                    creator_hint = norm_handle(seg)
                end -= 1
                continue
            break
        text = " - ".join(segments[:end])

    text = _TRAILING_VIEWS_AGE_RE.sub("", text).strip()
    text = _TRAILING_DUR_RE.sub("", text).strip()
    text = _TRAILING_MORE_RE.sub("", text).strip()
    return creator_hint, text


def extract_card_creator_and_title(card_label: str) -> tuple[str, str]:
    """Extract normalized ``(creator_hint, clean_title)`` from a YouTube/TikTok/IG card or tile label."""
    creator_hint, text = strip_youtube_card_metadata(card_label)
    if not text and not creator_hint:
        return "", ""
    clean_title = " ".join(text.casefold().split())[:180]
    return creator_hint, clean_title


def clean_video_title(title: str) -> str:
    """Normalize a video title or caption for cross-session matching."""
    _, cleaned = extract_card_creator_and_title(title)
    return cleaned


def _creators_compatible(a: str, b: str) -> bool:
    na = norm_handle(a)
    nb = norm_handle(b)
    if not na or not nb:
        return True
    if na == nb:
        return True
    compact_a = re.sub(r"[^a-z0-9]+", "", na)
    compact_b = re.sub(r"[^a-z0-9]+", "", nb)
    if (
        len(compact_a) >= 4
        and len(compact_b) >= 4
        and (compact_a == compact_b or compact_a in compact_b or compact_b in compact_a)
    ):
        return True
    return False


class WatchedVideoMemory:
    """Per-brand, per-platform watched-video memory with a 5-day TTL."""

    def __init__(self, path: Path | None, *, ttl_days: int = WATCHED_TTL_DAYS) -> None:
        self.path = Path(path) if path is not None else None
        self.ttl_days = max(1, int(ttl_days))
        self._mem: dict[str, Any] = {"version": 1, "buckets": {}}
        self._last_load_failed = False

    def _load_state(self) -> tuple[dict[str, Any], bool]:
        if self.path is None:
            return self._mem, True
        if not self.path.exists():
            return {"version": 1, "buckets": {}}, True
        try:
            raw = self.path.read_text(encoding="utf-8")
        except OSError as exc:
            log.warning("watched_memory: read failed (%s): %s", self.path, exc)
            return {"version": 1, "buckets": {}}, False
        except UnicodeDecodeError:
            quarantined = _quarantine_corrupt_file(self.path, label="watched_memory")
            return {"version": 1, "buckets": {}}, quarantined
        try:
            parsed = json.loads(raw)
        except ValueError:
            quarantined = _quarantine_corrupt_file(self.path, label="watched_memory")
            return {"version": 1, "buckets": {}}, quarantined
        if not isinstance(parsed, dict) or not isinstance(parsed.get("buckets"), dict):
            quarantined = _quarantine_corrupt_file(self.path, label="watched_memory")
            return {"version": 1, "buckets": {}}, quarantined
        return {"version": int(parsed.get("version") or 1), "buckets": dict(parsed["buckets"])}, True

    def _load(self) -> dict[str, Any]:
        store, ok_to_save = self._load_state()
        self._last_load_failed = not ok_to_save
        return store

    def _save(self, store: dict[str, Any]) -> None:
        if self.path is None:
            self._mem = store
            return
        if self._last_load_failed:
            log.warning("watched_memory: refusing to overwrite %s after load OSError", self.path)
            return
        try:
            _atomic_write_json(self.path, store)
        except OSError as exc:
            log.warning("watched_memory: save failed (%s): %s", self.path, exc)

    def _bucket_key(self, brand: str, platform: str) -> str:
        return f"{_brand_key(brand)}:{normalize_app(platform)}"

    def _active_entries(self, store: dict[str, Any], bkey: str, now_wib: datetime) -> list[dict[str, Any]]:
        raw = store.get("buckets", {}).get(bkey)
        if not isinstance(raw, list):
            return []
        cutoff = now_wib - timedelta(days=self.ttl_days)
        active: list[dict[str, Any]] = []
        for item in raw:
            if not isinstance(item, dict):
                continue
            ts = _parse_ts(item.get("watched_at"))
            if ts is None or ts <= cutoff:
                continue
            active.append(item)
        return active

    def count_active(self, brand: str, platform: str, *, now: datetime | None = None) -> int:
        if not brand or _is_off_limits_brand(brand):
            return 0
        now_wib = _as_wib(now)
        store = self._load()
        return len(self._active_entries(store, self._bucket_key(brand, platform), now_wib))

    def has_watched(
        self,
        brand: str,
        platform: str,
        *,
        video_id: str = "",
        creator: str = "",
        title: str = "",
        card_label: str = "",
        now: datetime | None = None,
    ) -> bool:
        """Return True when this video was watched for ``brand`` on ``platform`` within ``ttl_days``."""
        if not brand or _is_off_limits_brand(brand):
            return False
        norm_plat = normalize_app(platform)
        clean_vid = (video_id or "").strip()
        card_creator, card_title = extract_card_creator_and_title(card_label)
        clean_creator = norm_handle(creator) or card_creator
        clean_title = clean_video_title(title) or card_title
        tid = (
            stable_target_id(norm_plat, clean_creator, clean_title, explicit_id=clean_vid)
            if (clean_vid or clean_creator or clean_title)
            else ""
        )
        raw_card_norm = " ".join(strip_bidi(card_label or "").casefold().split())
        if not clean_vid and not clean_title and not clean_creator:
            return False

        now_wib = _as_wib(now)
        store = self._load()
        entries = self._active_entries(store, self._bucket_key(brand, norm_plat), now_wib)
        for rec in entries:
            rec_vid = str(rec.get("video_id") or "").strip()
            rec_tid = str(rec.get("target_id") or "").strip()
            rec_creator = str(rec.get("creator") or "").strip()
            rec_title = str(rec.get("title_norm") or "").strip()

            if clean_vid and rec_vid and clean_vid == rec_vid:
                return True
            if tid and rec_tid and tid == rec_tid and (clean_title or clean_vid):
                return True
            if clean_title and rec_title and len(clean_title) >= _MIN_EXACT_TITLE_LEN and clean_title == rec_title:
                if _creators_compatible(clean_creator, rec_creator):
                    return True
            min_sub = _MIN_SUBSTR_TITLE_LEN if (clean_creator and rec_creator) else _MIN_CREATORLESS_SUBSTR_LEN
            if rec_title and len(rec_title) >= min_sub:
                if (clean_title and rec_title in clean_title) or (raw_card_norm and rec_title in raw_card_norm):
                    if _creators_compatible(clean_creator, rec_creator):
                        return True
            if clean_title and len(clean_title) >= min_sub and rec_title and clean_title in rec_title:
                if _creators_compatible(clean_creator, rec_creator):
                    return True
        return False

    def record_watched(
        self,
        brand: str,
        platform: str,
        *,
        video_id: str = "",
        creator: str = "",
        title: str = "",
        card_label: str = "",
        now: datetime | None = None,
    ) -> dict[str, Any] | None:
        """Persist one watched video and prune entries older than ``ttl_days``."""
        if not brand or _is_off_limits_brand(brand):
            return None
        norm_plat = normalize_app(platform)
        clean_vid = (video_id or "").strip()
        card_creator, card_title = extract_card_creator_and_title(card_label)
        clean_creator = norm_handle(creator) or card_creator
        clean_title = clean_video_title(title) or card_title
        if not clean_vid and not clean_title:
            return None
        tid = stable_target_id(norm_plat, clean_creator, clean_title, explicit_id=clean_vid)
        now_wib = _as_wib(now)
        rec = {
            "video_id": clean_vid,
            "target_id": tid,
            "creator": clean_creator,
            "title_norm": clean_title,
            "watched_at": now_wib.isoformat(timespec="seconds"),
        }

        store, ok_to_save = self._load_state()
        self._last_load_failed = not ok_to_save
        if not ok_to_save:
            log.warning("watched_memory: skipping save to %s because prior load failed", self.path)
            return None
        bkey = self._bucket_key(brand, norm_plat)
        active = self._active_entries(store, bkey, now_wib)
        filtered = [
            old
            for old in active
            if not (
                (clean_vid and old.get("video_id") == clean_vid)
                or (tid and old.get("target_id") == tid)
                or (
                    clean_title
                    and len(clean_title) >= _MIN_EXACT_TITLE_LEN
                    and old.get("title_norm") == clean_title
                    and _creators_compatible(clean_creator, str(old.get("creator") or ""))
                )
            )
        ]
        filtered.append(rec)
        store.setdefault("buckets", {})[bkey] = filtered[-MAX_ENTRIES_PER_BUCKET:]
        self._save(store)
        return rec

    def filter_unwatched(
        self,
        brand: str,
        platform: str,
        items: list[_T],
        *,
        label_fn: Callable[[_T], str],
        creator_fn: Callable[[_T], str] | None = None,
        id_fn: Callable[[_T], str] | None = None,
        now: datetime | None = None,
    ) -> list[_T]:
        """Keep only items not watched within ``ttl_days``, preserving order."""
        out: list[_T] = []
        for item in items:
            lbl = label_fn(item) or ""
            cr = creator_fn(item) if creator_fn is not None else ""
            vid = id_fn(item) if id_fn is not None else ""
            if not self.has_watched(brand, platform, video_id=vid, creator=cr, card_label=lbl, now=now):
                out.append(item)
        return out

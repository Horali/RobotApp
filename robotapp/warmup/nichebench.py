"""Offline S11 replay and one guarded vtubers probe."""

from __future__ import annotations

import argparse
import json
import logging
import math
import os
import re
import shutil
import subprocess
import time
from collections import Counter
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime, time as wall_time, timedelta
from pathlib import Path
from statistics import mean
from xml.etree import ElementTree

from .. import timezone
from ..adb import AdbLinkLostError, AdbPhone
from ..cli import ensure_vpn
from ..errors import NeedsHuman, NonRecoverableStop
from ..play_sheet import dismiss_control, says_play_sheet
from ..reconnect import is_wifi_serial, load_transport_cache
from ..recovery import detect_non_recoverable
from ..spaces import restore_screen_timeout, wake_screen_stealth
from ..ui import Element, U2Screen
from ..vpn import ensure_standby_active, vpn_ready, vpn_state
from ..window import BUILD_MODE_ENV, LockHeld, OutsideWindow, PhoneLock, WIB, WindowGuard
from . import creators
from .base import SessionCutoff, WarmupSessionDriver, _is_fatal_stop, filter_app_elements
from .feed_enrich import enrich_feed_niche
from .first_post import FEED_TABS, PhoneGateReader, _tiktok_studio_state, account_health, refresh_feed_tab
from .instagram import InstagramWarmup, reel_authors, reel_metadata
from .niche_extract import extract_niche_signals
from .plan import is_own_account, stable_target_id
from .playback_proof import (
    PlaybackProofObserver,
    extract_player_time_s,
    is_paused_or_loading,
    read_app_search_reservations,
    score_session_metrics,
    stable_watch_id,
)
from .probe_device import (
    _PinnedTransportAdbPhone,
    open_pinned_probe_phone,
    open_pinned_usb_phone,
    verify_probe_account,
    verify_u2_binding,
)
from .probe_recovery import recover_probe_cleanup
from .replay_screen import (
    REPLAY_SCENARIOS, ReplayPhone, ReplayWarmupDriver, SimClock, XmlReplayScreen,
    build_vtubers_spec, load_xml_elements,
)
from .search_budget import can_live_search, default_ledger_path
from .seed_steer import (
    MAX_SEED_PHASE_S,
    SeedTarget,
    is_real_video_player,
    is_youtube_blank_litho_shorts_container,
    norm_handle_strict,
    pick_seed_targets,
    strip_bidi,
)
from .seedbench import FROZEN_VTUBERS_TERMS, LEGACY_VTUBERS_TERMS, normalize_apps, verify_frozen_niche_list
from .tiktok import TikTokWarmup
from .youtube import YouTubeWarmup, extract_youtube_handle

ROOT = Path(__file__).resolve().parents[2]
SHARED_DATA = ROOT.with_name("RobotApp") / "data"
WORKTREE_DATA = ROOT / "data"
PROBE_LEARNED_CREATORS_PATH = WORKTREE_DATA / "probe_learned_creators.json"
S11_NAME = "s11-2026-12-14"
BRAND = "a3fbbea9b9fb493bb1473577aa94ad95"
USER = 11
MODEL = "Infinix_X6815D"
VTUBERS_USB_SERIAL = "0953925324001286"
HANDLES = {"instagram": "horalixscripts8", "tiktok": "vtubersclips70", "youtube": "vtubersclips90"}
RUNNERS = {"instagram": InstagramWarmup, "tiktok": TikTokWarmup, "youtube": YouTubeWarmup}
ALIASES = {"ig": "instagram", "tt": "tiktok", "yt": "youtube"}
DUMP_NAME = re.compile(r"^[a-z0-9][a-z0-9_-]{0,47}$")
EMAIL = re.compile(r"[\w.+%-]+@[\w.-]+\.[a-zA-Z]{2,}")
VPN_DROP = re.compile(r'vpn_dropped|sfa dead|sfa_alive["\']?\s*[=:]\s*false|vpn (?:is )?down|vpn not ready', re.I)
VPN_UP = re.compile(r"\bvpn (?:user 11 )?(?:ok|recovered|restored)\b", re.I)
CHROME = re.compile(r"^(?:discover|see more|home|reels|shorts|for you|message|loading|please wait|"
                    r"no results|something went wrong|try again|placeholder|\W*)(?:[ .…]*)$", re.I)
ADS = re.compile(r"^(?:sponsored\b|paid partnership\b|advertisement\b|ad(?:\s+\d+\s+of\s+\d+)?$)", re.I)

# Each directory has a role. Labels remain stable when the production code changes.
CASES = {
    "ig1": ("ig1_no_hololive_official", "seed"),
    "ig2": ("ig2_placeholder_to_accounts", "seed"),
    **{f"ig-seed-s11{x}": (f"ig_seed_s11{x}", "guard" if x in "ab" else "seed") for x in "abcde"},
    **{f"igfeed{x}": (f"igfeed{x}", "negative_feed") for x in "12"},
    **{f"ig-feed-s11{x}": (f"ig_feed_s11{x}", "feed") for x in "bcd"},
    "yt1": ("yt1_offscreen_channels_chip", "seed"),
    "yt2": ("yt2_autocomplete_open", "seed"),
    **{f"yt-seed-s11{x}": (f"yt_seed_s11{x}", "guard" if x in "abc" else "seed") for x in "abcdef"},
    **{f"tt-health-s11{x}": (f"tt_health_s11{x}", "health") for x in "abc"},
    **{f"tt-health-ocr-s11{x}": (f"tt_health_ocr_s11{x}", "health") for x in "def"},
    "tt-health-baseline": ("tt_health_baseline", "health"),
}
LEGACY_SEED_ONLY = {
    "tt_dec5_systemui_home_blocks_search", "tt_live_kfv_search_button",
    "tt_play_or_perm_popup_over_search", "tt_bidi_handle_and_follow_avoidance",
    "tt_no_typo_search_and_clear_d39",
}


@dataclass
class CaseResult:
    name: str
    app: str
    kind: str
    passed: bool = False
    reason: str = ""
    sources: list[str] = field(default_factory=list)
    checkpoints: dict = field(default_factory=dict)
    seed_time: float | None = None
    search_ok: bool = False
    seeded_handles: list[str] = field(default_factory=list)
    wrong_profiles: list[str] = field(default_factory=list)
    verified_handles: list[str] = field(default_factory=list)
    verified_seeds: int = 0
    niche_watch_s: float = 0.0
    all_watch_s: float = 0.0
    feed_hits: int = 0
    feed_total: int = 0
    vpn_drops: int = 0


def frozen_checksum() -> str:
    digest = verify_frozen_niche_list()
    if tuple(sorted(creators.niche_terms("vtubers"))) != FROZEN_VTUBERS_TERMS:
        raise RuntimeError("production vtubers terms differ from the frozen baseline")
    return digest


def load_dump(path: Path) -> list[Element] | None:
    if path.suffix == ".xml":
        # Parse before using the existing loader, which accepts an empty screen.
        ElementTree.parse(path)
        return load_xml_elements(path)
    rows = json.loads(path.read_bytes())
    if not isinstance(rows, list) or not any(isinstance(row, dict) and "bounds" in row for row in rows) and rows:
        return None  # Recorded report or ledger, not a UI hierarchy.
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("bounds"), (tuple, list)):
            raise ValueError("UI node has no bounds")
        if len(row["bounds"]) != 4 or any(not isinstance(value, int) for value in row["bounds"]):
            raise ValueError("UI node has invalid bounds")
        if any(row.get(key) is not None and not isinstance(row[key], str)
               for key in ("text", "desc", "resource_id", "id")):
            raise ValueError("UI node has a non-text label or resource ID")
    return [
        Element(
            text=row.get("text") or "", desc=row.get("desc") or "",
            resource_id=row.get("resource_id") or row.get("id") or "",
            bounds=tuple(row["bounds"]), enabled=row.get("enabled", True),
            clickable=row.get("clickable", False), selected=row.get("selected", False),
            checked=row.get("checked", False),
        )
        for row in rows
    ]


def count_vpn_drops(log_text: str) -> int:
    """Count transitions into a recorded outage, including an outage at startup."""
    down = False
    drops = 0
    for line in log_text.splitlines():
        if VPN_UP.search(line):
            down = False
        elif VPN_DROP.search(line) and not down:
            down = True
            drops += 1
    return drops


def real_feed_text(text: str) -> bool:
    normalized = " ".join(text.split())
    words = normalized.lower().split()
    chrome_words = {"discover", "home", "reels", "shorts", "message", "search", "profile", "you"}
    return bool(normalized and not CHROME.fullmatch(normalized) and not ADS.match(normalized)
                and not set(words).issubset(chrome_words)
                and not re.search(r"\b127\.0\.0\.1(?::\d+)?\b", normalized))


def has_ad(elements: list[Element]) -> bool:
    return any(ADS.match(value.strip()) for el in elements for value in (el.text, el.desc))


def score_feed(result: CaseResult, items: list[dict], limit: int) -> None:
    seen = set()
    for item in items[:limit]:
        niche_text = str(item.get("niche_text") or item.get("text") or "").strip()
        raw_text = str(item.get("text") or niche_text).strip()
        creator = str(item.get("creator") or "").strip()
        key = item.get("id")
        has_img = bool(str(item.get("image_reason") or "").strip())
        if not key or key in seen or item.get("ad") or (not has_img and not real_feed_text(raw_text)):
            continue
        seen.add(key)
        result.feed_total += 1
        result.feed_hits += has_img or creators.is_niche(
            niche_text,
            "vtubers",
            creator_handle=creator,
            ocr_text=str(item.get("ocr_text") or ""),
        )


def playback_identity(worker, elements: list[Element], *, long_form: bool) -> tuple[str, str] | None:
    """Require the real player surface plus distinct, attributable metadata."""
    app = worker.spec.platform
    if has_ad(elements) or not is_real_video_player(app, elements, long_form=long_form):
        return None
    if app == "instagram":
        author, caption = reel_metadata(elements)
    elif app == "youtube":
        if long_form:
            caption, author = worker._extract_watch_meta(elements)
        else:
            author, caption = worker._extract_shorts_meta(elements)
    else:
        author, caption = worker._extract_meta(elements)
    author = norm_handle_strict(author)
    if not author or not real_feed_text(caption) or norm_handle_strict(caption) == author:
        return None
    return author, caption


def _resolve_youtube_shorts_elements(worker, screen, elements: list[Element]) -> list[Element]:
    """Resolve a blank-label Litho YouTube Shorts frame with one OCR read when guarded checks allow it."""
    if getattr(worker.spec, "platform", None) != "youtube":
        return elements
    if isinstance(screen, CapturedScreen):
        return elements
    if (
        is_real_video_player("youtube", elements, long_form=False)
        and playback_identity(worker, elements, long_form=False) is not None
    ):
        return elements
    if not is_youtube_blank_litho_shorts_container(elements):
        # Cause (2026-12-15, pm_yt_seed_1803): the middle and end reads showed a real player with partly
        # labelled controls (so it is not a blank Litho frame) but no caption; identity was None and the proof
        # failed with identity_unreadable. One OCR read fills the missing caption. Still fail closed.
        if not (
            is_real_video_player("youtube", elements, long_form=False)
            and not _is_seed_or_search_residue("youtube", elements)
            and not has_ad(elements)
            and not is_paused_or_loading("youtube", elements, long_form=False)
        ):
            return elements
        try:
            ocr_els = filter_app_elements(screen.elements(force_ocr=True))
        except TypeError:
            return elements
        return ocr_els if playback_identity(worker, ocr_els, long_form=False) is not None else elements
    if (
        _is_seed_or_search_residue("youtube", elements)
        or has_ad(elements)
        or is_paused_or_loading("youtube", elements, long_form=False)
    ):
        return elements
    try:
        return filter_app_elements(screen.elements(force_ocr=True))
    except TypeError:
        return elements


def _allowed_seed_handles(app: str) -> set[str]:
    return {
        norm_handle_strict(handle)
        for target in pick_seed_targets("vtubers", app)
        for handle in (target.handle, *target.alternate_handles)
    } | set(creators.platform_seed_allowlist("vtubers", app))


def _ledger_entry_key(entry: dict) -> tuple[str, str, str, str, str, bool]:
    return (
        str(entry.get("ts") or ""),
        str(entry.get("wib_date") or ""),
        str(entry.get("app") or "").strip().lower(),
        str(entry.get("query") or "").strip().casefold(),
        str(entry.get("mode") or "").strip().lower(),
        bool(entry.get("ok")),
    )


def _diff_ledger_entries(prev_keys: list[tuple], entries: list[dict]) -> tuple[list[dict], list[tuple]]:
    """Return newly added ledger entries, handling appends, rollovers, and list replacement."""
    keys = [_ledger_entry_key(entry) for entry in entries]
    if not prev_keys:
        return list(entries), keys
    if not keys:
        return [], []
    if len(keys) >= len(prev_keys) and keys[:len(prev_keys)] == prev_keys:
        return list(entries[len(prev_keys):]), keys
    max_overlap = min(len(prev_keys), len(keys))
    for overlap in range(max_overlap, 0, -1):
        if prev_keys[-overlap:] == keys[:overlap]:
            return list(entries[overlap:]), keys
    remaining = Counter(prev_keys)
    added: list[dict] = []
    for entry, key in zip(entries, keys):
        if remaining[key] > 0:
            remaining[key] -= 1
        else:
            added.append(entry)
    return added, keys


def _event_app_matches(platform: str, event_app: object) -> bool:
    if event_app is None:
        return True
    raw = str(event_app).strip().lower()
    if not raw:
        return True
    return ALIASES.get(raw, raw) == platform


def _seed_watch_kind_matches(event_kind: object, long_form: bool) -> bool:
    kind = str(event_kind or "").strip().lower()
    if not kind:
        return True
    if kind == "long":
        return bool(long_form)
    if kind in {"short", "reel", "video"}:
        return not bool(long_form)
    return False


class WatchEvidence:
    """Pair each production seed event with the actual watch call and its UI."""

    def __init__(
        self,
        worker,
        *,
        require_playback_proof: bool = False,
        proof_observer: PlaybackProofObserver | None = None,
        evidence_dir: Path | None = None,
    ):
        self.worker = worker
        self.require_playback_proof = bool(require_playback_proof)
        self.events = []
        self.verified = set()
        self.stream_verified = set()
        self.pending = None
        self.niche_watch_s = 0.0
        self.allowed = _allowed_seed_handles(worker.spec.platform)
        self.opened_allowed: set[str] = set()
        self.verified_names: dict[str, str] = {}
        self.metric_events: list[dict] = []
        self.playback_evidence: list[dict] = []
        self.nsf2_metrics: dict | None = None
        self._search_count = 0
        self._unmatched_reserved_queries: list[str] = []
        self._active_profile: str | None = None
        self._verified_seed_ids: dict[str, str] = {}
        self._verified_stream_ids: set[str] = set()
        driver = worker.driver
        self._ledger_seen_keys: list[tuple] = (
            [_ledger_entry_key(entry) for entry in read_app_search_reservations(driver.search_ledger_path, worker.spec.platform)]
            if self.require_playback_proof
            else []
        )
        self.proof_observer = (
            proof_observer
            if proof_observer is not None
            else (
                PlaybackProofObserver(
                    getattr(worker, "phone", None) or driver.phone,
                    worker.spec.platform,
                    clock=driver.clock,
                    crop_dir=(evidence_dir / "playback_crops") if evidence_dir is not None else None,
                    rel_root=evidence_dir,
                )
                if self.require_playback_proof
                else None
            )
        )
        emit = driver.emit
        watch = driver.watch_slice_loop

        def default_phase() -> str:
            return "search_stream" if getattr(worker.spec, "search_stream", False) else "seed"

        def sync_search_reservations(phase: str | None = None) -> None:
            if not self.require_playback_proof:
                return
            entries = read_app_search_reservations(driver.search_ledger_path, worker.spec.platform)
            added, keys = _diff_ledger_entries(self._ledger_seen_keys, entries)
            self._ledger_seen_keys = keys
            if not added:
                return
            use_phase = phase or default_phase()
            for entry in added:
                self._search_count += 1
                query = str(entry.get("query") or "")
                self._unmatched_reserved_queries.append(query.strip().casefold())
                self.metric_events.append({"kind": "search", "phase": use_phase})
                self.playback_evidence.append({
                    "t": "search_reserved",
                    "app": worker.spec.platform,
                    "search_index": self._search_count,
                    "phase": use_phase,
                    "query": query,
                    "ts": entry.get("ts"),
                })

        self._sync_search_reservations = sync_search_reservations

        def read_player_state(long_form: bool) -> dict:
            screen = getattr(worker, "screen", None) or driver.screen
            elements = filter_app_elements(screen.elements())
            if isinstance(screen, CapturedScreen) and not screen.last_saved_read:
                return {
                    "identity": None,
                    "niche_text": "",
                    "extra_authors": set(),
                    "post_time": "",
                    "music_text": "",
                    "ad_detected": False,
                    "real_player": False,
                    "paused_or_loading": False,
                    "player_time_s": None,
                }
            if not long_form:
                elements = _resolve_youtube_shorts_elements(worker, screen, elements)
            ad_detected = has_ad(elements)
            real_player = is_real_video_player(worker.spec.platform, elements, long_form=long_form)
            paused = is_paused_or_loading(worker.spec.platform, elements, long_form=long_form)
            identity = playback_identity(worker, elements, long_form=long_form)
            extra_authors = set(reel_authors(elements)) if worker.spec.platform == "instagram" else set()
            if worker.spec.platform == "tiktok":
                post_time, music_text = (
                    next((strip_bidi(e.text).casefold() for e in elements if e.resource_id.endswith(suffix) and e.text), "")
                    for suffix in (":id/tv_post_time", ":id/ptm")
                )
            else:
                post_time, music_text = "", ""
            niche_text = ""
            ocr_text = ""
            niche_signals: dict[str, object] = {}
            if identity is not None:
                sig = extract_niche_signals(
                    worker.spec.platform,
                    elements,
                    creator=identity[0],
                    caption=identity[1],
                    screen_size=screen.size() if hasattr(screen, "size") else (1080, 2460),
                )
                niche_text = sig.text or " ".join(identity)
                ocr_text = sig.ocr_text
                if sig.display_name:
                    niche_signals["display_name"] = sig.display_name
                if sig.audio:
                    niche_signals["audio"] = sig.audio
                if sig.search_topic:
                    niche_signals["search_topic"] = sig.search_topic
                if sig.handles:
                    niche_signals["handles"] = list(sig.handles)
                if sig.extra:
                    niche_signals["extra"] = list(sig.extra)
                if sig.ocr_text:
                    niche_signals["ocr_text"] = sig.ocr_text
            return {
                "identity": identity,
                "niche_text": niche_text,
                "ocr_text": ocr_text,
                "niche_signals": niche_signals,
                "extra_authors": extra_authors,
                "post_time": post_time,
                "music_text": music_text,
                "ad_detected": ad_detected,
                "real_player": real_player,
                "paused_or_loading": paused,
                "player_time_s": extract_player_time_s(elements),
            }

        def flush_pending() -> None:
            if not self.require_playback_proof or not isinstance(self.pending, dict):
                return
            pend = self.pending
            self.pending = None
            if pend["is_ad_or_chrome"]:
                return
            verified_playback = bool(pend["verdict"].verified)
            if not verified_playback or pend["spent"] <= 0.0:
                return
            identity = pend["identity"]
            item_mode = pend["item_mode"]
            phase = "quick_skip" if item_mode == "quick_skip" else "feed"
            is_niche = False if (identity is not None and not pend["niche_hit"]) else None
            self.metric_events.append({
                "kind": "watch",
                "phase": phase,
                "video_id": pend["video_id"],
                "verified_playback": True,
                "full_watch": False,
                "eligible": True,
                "is_niche": is_niche,
                "seconds": float(pend["spent"]),
            })

        self._flush_pending = flush_pending

        def observe_watch(seconds):
            if self.require_playback_proof:
                flush_pending()
                sync_search_reservations()
                item = driver.item
                long_form = bool(item and item.get("long_form"))
                item_mode = str(item.get("mode") or "") if item else ""
                item_kind = str(item.get("kind") or "") if item else ""
                item_image_reason = str(item.get("image_reason") or "").strip() if item else ""
                active_profile = self._active_profile
                search_count_at_start = self._search_count
                start_state = read_player_state(long_form)
                spent, verdict, end_state = self.proof_observer.observe_watch(
                    driver,
                    watch,
                    seconds,
                    long_form=long_form,
                    start_state=start_state,
                    read_end_state=lambda: read_player_state(long_form),
                )
                ad_detected = bool(
                    start_state["ad_detected"]
                    or end_state["ad_detected"]
                    or item_kind == "ad"
                    or item_mode == "ad"
                )
                real_player = bool(start_state["real_player"] and end_state["real_player"])
                is_ad_or_chrome = ad_detected or not real_player
                identity = start_state["identity"] if (verdict.identity_stable and not is_ad_or_chrome) else None
                video_id = (
                    stable_watch_id(
                        worker.spec.platform,
                        identity[0],
                        identity[1],
                        post_time=start_state["post_time"],
                        music_text=start_state["music_text"],
                    )
                    if identity is not None
                    else ""
                )
                text_niche_hit = (
                    bool(
                        creators.is_niche(
                            start_state.get("niche_text") or " ".join(identity),
                            "vtubers",
                            creator_handle=identity[0],
                            ocr_text=str(start_state.get("ocr_text") or ""),
                        )
                    )
                    if identity is not None
                    else False
                )
                niche_hit = text_niche_hit or (bool(item_image_reason) and identity is not None)
                ev_row = {
                    "t": "playback_proof",
                    "video_id": video_id,
                    "requested_s": round(float(seconds), 3),
                    "spent_s": round(float(spent), 3),
                    "niche_hit": niche_hit,
                    **verdict.to_dict(),
                }
                if identity is not None and start_state.get("niche_signals"):
                    ev_row["niche_signals"] = dict(start_state["niche_signals"])
                if item_image_reason:
                    ev_row["image_reason"] = item_image_reason
                self.playback_evidence.append(ev_row)
                self.pending = {
                    "identity": identity,
                    "extra_authors": start_state["extra_authors"],
                    "post_time": start_state["post_time"],
                    "music_text": start_state["music_text"],
                    "spent": float(spent),
                    "requested_s": float(seconds),
                    "effective_target_s": float(
                        getattr(driver, "_watch_target_s", None)
                        if getattr(driver, "_watch_target_s", None) is not None
                        else seconds
                    ),
                    "text_niche_hit": text_niche_hit,
                    "niche_hit": niche_hit,
                    "image_reason": item_image_reason,
                    "verdict": verdict,
                    "video_id": video_id,
                    "long_form": long_form,
                    "item_kind": item_kind,
                    "item_mode": item_mode,
                    "ad_detected": ad_detected,
                    "real_player": real_player,
                    "is_ad_or_chrome": is_ad_or_chrome,
                    "active_profile": active_profile,
                    "search_count_at_start": search_count_at_start,
                }
                return spent

            self.pending = None
            item = driver.item
            long_form = bool(item and item["long_form"])
            item_image_reason = str(item.get("image_reason") or "").strip() if item else ""

            def read_frame():
                state = read_player_state(long_form)
                if state["identity"] is None:
                    return None, ""
                frame_tuple = (
                    state["identity"],
                    state["extra_authors"],
                    state["post_time"],
                    state["music_text"],
                )
                return frame_tuple, str(state.get("niche_text") or "")

            frame, frame_niche_text = read_frame()
            spent = watch(seconds)
            # The legacy simulator advances its video index as the watch returns.
            if (frame is not None and seconds > 0 and spent >= seconds
                    and (isinstance(driver, ReplayWarmupDriver) or ((after := read_frame())[0] is not None and after[0][0] == frame[0]))):
                niche_hit = bool(item_image_reason) or creators.is_niche(
                    frame_niche_text or " ".join(frame[0]),
                    "vtubers",
                    creator_handle=frame[0][0],
                )
                if niche_hit:
                    self.niche_watch_s += spent
                self.pending = (*frame, spent, niche_hit)
            return spent

        def _append_unverified_watch(phase: str) -> None:
            self.metric_events.append({
                "kind": "watch",
                "phase": phase,
                "video_id": "",
                "verified_playback": False,
                "full_watch": False,
                "eligible": False,
                "is_niche": None,
                "seconds": 0.0,
            })

        def observe_event(event):
            self.events.append(event)
            if self.require_playback_proof:
                sync_search_reservations()
            ev_type = event.get("t")
            if ev_type == "search" and self.require_playback_proof:
                ev_query = str(event.get("query") or "").strip().casefold()
                matched_idx = next(
                    (idx for idx, reserved_q in enumerate(self._unmatched_reserved_queries) if reserved_q == ev_query),
                    None,
                )
                if matched_idx is not None:
                    self._unmatched_reserved_queries.pop(matched_idx)
                else:
                    self._search_count += 1
                    use_phase = default_phase()
                    self.metric_events.append({"kind": "search", "phase": use_phase})
                    self.playback_evidence.append({
                        "t": "search_recorded",
                        "app": worker.spec.platform,
                        "search_index": self._search_count,
                        "phase": use_phase,
                        "query": str(event.get("query") or ""),
                        "ok": bool(event.get("ok")),
                    })
            elif ev_type == "seed_profile":
                if self.require_playback_proof:
                    flush_pending()
                actual = norm_handle_strict(event.get("actual") or "")
                expected = norm_handle_strict(event.get("expected") or "")
                if event.get("ok") and not event.get("wrong_profile") and actual == expected and actual in self.allowed:
                    self.opened_allowed.add(actual)
                    self._active_profile = actual
                    dname = strip_bidi(event.get("display_name") or "").casefold()
                    if dname:
                        self.verified_names[actual] = dname
                elif self.require_playback_proof:
                    self._active_profile = None
            elif ev_type == "seed_watch":
                if self.require_playback_proof:
                    if not isinstance(self.pending, dict):
                        _append_unverified_watch("seed")
                    else:
                        pend = self.pending
                        handle = norm_handle_strict(event.get("handle") or "")
                        identity = pend["identity"]
                        author = identity[0] if identity is not None else ""
                        vname = self.verified_names.get(handle, "")
                        creator_matches = bool(handle) and identity is not None and (
                            author == handle
                            or handle in pend["extra_authors"]
                            or (bool(vname) and strip_bidi(author).casefold() == vname)
                        )
                        app_ok = _event_app_matches(worker.spec.platform, event.get("app"))
                        kind_ok = _seed_watch_kind_matches(event.get("kind"), pend["long_form"])
                        # A mismatched event must never consume a different pending watch.
                        if (not app_ok or not kind_ok
                                or (not pend["is_ad_or_chrome"] and identity is not None and not creator_matches)):
                            _append_unverified_watch("seed")
                        else:
                            self.pending = None
                            if pend["is_ad_or_chrome"]:
                                _append_unverified_watch("seed")
                            else:
                                video_id = pend["video_id"]
                                verified_playback = bool(pend["verdict"].verified)
                                attributed = bool(
                                    identity is not None
                                    and creator_matches
                                    and handle == pend["active_profile"]
                                    and handle in self.opened_allowed
                                    and handle in self.allowed
                                )
                                strict_niche = bool(pend["text_niche_hit"]) if identity is not None else None
                                eff_target = float(pend.get("effective_target_s") or pend["requested_s"])
                                full_watch = bool(
                                    verified_playback
                                    and event.get("full_watch") is True
                                    and pend["requested_s"] > 0
                                    and pend["spent"] >= eff_target - 0.25
                                    and bool(video_id)
                                    and attributed
                                    and strict_niche is True
                                )
                                eligible = bool(attributed)
                                if (
                                    attributed
                                    and verified_playback
                                    and full_watch
                                    and strict_niche is True
                                    and bool(video_id)
                                    and pend["search_count_at_start"] > 0
                                ):
                                    self._verified_seed_ids.setdefault(video_id, handle)
                                self.metric_events.append({
                                    "kind": "watch",
                                    "phase": "seed",
                                    "video_id": video_id,
                                    "verified_playback": verified_playback,
                                    "full_watch": full_watch,
                                    "eligible": eligible,
                                    "is_niche": strict_niche,
                                    "seconds": float(pend["spent"]),
                                })
                else:
                    if self.pending:
                        (author, caption), extra_authors, post_time, music_text, spent, niche_hit = self.pending
                        handle = norm_handle_strict(event.get("handle") or "")
                        vname = self.verified_names.get(handle, "")
                        attributed = handle in self.opened_allowed and (
                            author == handle
                            or handle in extra_authors
                            or (bool(vname) and strip_bidi(author).casefold() == vname)
                        )
                        if attributed:
                            if event.get("full_watch") is True:
                                self.verified.add((handle, " ".join(caption.casefold().split()), post_time, music_text))
                            if not niche_hit and (event.get("full_watch") is True or event.get("kind") == "long"):
                                self.niche_watch_s += spent
                    self.pending = None
            elif ev_type == "search_stream_item":
                if self.require_playback_proof:
                    if not isinstance(self.pending, dict):
                        _append_unverified_watch("search_stream")
                    elif not _event_app_matches(worker.spec.platform, event.get("app")):
                        _append_unverified_watch("search_stream")
                    else:
                        pend = self.pending
                        self.pending = None
                        if pend["is_ad_or_chrome"]:
                            _append_unverified_watch("search_stream")
                        else:
                            identity = pend["identity"]
                            video_id = pend["video_id"]
                            verified_playback = bool(pend["verdict"].verified)
                            strict_niche = (
                                bool(pend["niche_hit"]) and str(event.get("kind") or "").strip().lower() != "off"
                                if identity is not None
                                else None
                            )
                            eff_target = float(pend.get("effective_target_s") or pend["requested_s"])
                            full_watch = bool(
                                verified_playback
                                and event.get("full_watch") is True
                                and pend["requested_s"] > 0
                                and pend["spent"] >= eff_target - 0.25
                                and bool(video_id)
                                and strict_niche is True
                            )
                            eligible = bool(verified_playback and pend["real_player"] and not pend["ad_detected"])
                            if (
                                verified_playback
                                and full_watch
                                and strict_niche is True
                                and bool(video_id)
                                and pend["search_count_at_start"] > 0
                            ):
                                self._verified_stream_ids.add(video_id)
                            self.metric_events.append({
                                "kind": "watch",
                                "phase": "search_stream",
                                "video_id": video_id,
                                "verified_playback": verified_playback,
                                "full_watch": full_watch,
                                "eligible": eligible,
                                "is_niche": strict_niche,
                                "seconds": float(pend["spent"]),
                            })
                else:
                    if self.pending and event.get("full_watch") is True:
                        identity, _, post_time, music_text, _, niche_hit = self.pending
                        if niche_hit:
                            self.stream_verified.add((*identity, post_time, music_text))
                    self.pending = None
            emit(event)

        def _capture_attr(obj, name: str) -> tuple[bool, bool, object]:
            in_dict = hasattr(obj, "__dict__") and name in obj.__dict__
            return in_dict, hasattr(obj, name), getattr(obj, name, None)

        self._detached = False
        self._saved_hooks: list[tuple[str, tuple[bool, bool, object]]] = [
            ("watch_slice_loop", _capture_attr(driver, "watch_slice_loop")),
            ("emit", _capture_attr(driver, "emit")),
        ]
        driver.watch_slice_loop = observe_watch
        driver.emit = observe_event
        if self.require_playback_proof:
            orig_begin_item = getattr(driver, "begin_item", None)
            if callable(orig_begin_item):
                self._saved_hooks.append(("begin_item", _capture_attr(driver, "begin_item")))

                def observe_begin_item(*args, **kwargs):
                    flush_pending()
                    sync_search_reservations()
                    return orig_begin_item(*args, **kwargs)

                driver.begin_item = observe_begin_item
            self._saved_hooks.append(("nsf2_verified_count", _capture_attr(driver, "nsf2_verified_count")))
            driver.nsf2_verified_count = self.verified_count

    def detach(self) -> None:
        """Restore original driver hooks so post-seed feed watches never mutate seed evidence."""
        if self._detached:
            return
        self._detached = True
        driver = self.worker.driver
        for name, (in_dict, present, value) in self._saved_hooks:
            if in_dict:
                setattr(driver, name, value)
            elif hasattr(driver, "__dict__") and name in driver.__dict__:
                driver.__dict__.pop(name, None)
            elif present:
                setattr(driver, name, value)
            elif hasattr(driver, name):
                delattr(driver, name)

    def verified_count(self) -> int:
        """Return current strict full unique credited watch count without granting pending credit."""
        if not self.require_playback_proof:
            return len(self.verified)
        return int(score_session_metrics(self.metric_events)["niche_watches"])

    def score(self, result: CaseResult) -> None:
        driver = self.worker.driver
        driver.end_item()
        if self.require_playback_proof:
            self._flush_pending()
            self._sync_search_reservations()
        allowed = self.allowed
        opened = set()
        wrong = set()
        for event in self.events:
            if event.get("t") != "seed_profile":
                continue
            actual = norm_handle_strict(event.get("actual") or "")
            expected = norm_handle_strict(event.get("expected") or "")
            if event.get("wrong_profile") or actual != expected or actual not in allowed:
                wrong.add(actual or "(handle unreadable)")
            elif event.get("ok"):
                opened.add(actual)
        result.search_ok = any(ev.get("t") == "search" and ev.get("ok") for ev in self.events)
        result.seeded_handles = sorted(opened)
        result.wrong_profiles = sorted(wrong)
        result.checkpoints["runner_niche_watch_s"] = sum(
            item["watched_s"] for item in driver.items_log if item["kind"] == "niche"
        )
        result.checkpoints["reported_seed_watches"] = sum(ev.get("t") == "seed_watch" for ev in self.events)
        if self.require_playback_proof:
            metrics = score_session_metrics(self.metric_events)
            self.nsf2_metrics = metrics
            credited_ids = {
                video_id
                for bucket in metrics["per_search_buckets"]
                for video_id in bucket["video_ids"]
            }
            strict_seeds = {
                video_id: handle
                for video_id, handle in self._verified_seed_ids.items()
                if video_id in credited_ids and handle in opened
            }
            self.stream_verified = self._verified_stream_ids & credited_ids
            result.verified_seeds = len(strict_seeds)
            result.verified_handles = sorted(set(strict_seeds.values()))
            result.passed = (
                result.search_ok
                and bool(opened)
                and not wrong
                and result.verified_seeds >= 3
                and metrics["searches"] > 0
            )
            result.all_watch_s = float(metrics["all_watch_s"])
            result.niche_watch_s = min(result.all_watch_s, float(metrics["niche_watch_s"]))
            result.checkpoints["nsf2_metrics"] = metrics
            result.checkpoints["playback_evidence_count"] = len(self.playback_evidence)
            result.checkpoints["playback_verified_watches"] = sum(
                1 for row in self.playback_evidence if row.get("t") == "playback_proof" and row.get("verified")
            )
            return
        result.verified_seeds = sum(handle in opened for handle, *_ in self.verified)
        result.verified_handles = sorted({handle for handle, *_ in self.verified if handle in opened})
        result.passed = result.search_ok and bool(opened) and not wrong and result.verified_seeds >= 3
        result.all_watch_s = sum(item["watched_s"] for item in driver.items_log)
        result.niche_watch_s = min(result.all_watch_s, self.niche_watch_s)


class CapturedScreen(XmlReplayScreen):
    """Use existing fixtures before the incident and the saved frames at checkpoints.

    Once a runner reaches a capture, uncaptured follow-up surfaces stay empty.
    A caption, profile tile, or recorded result is never turned into a player.
    """

    def __init__(self, result: CaseResult, frames: dict[str, list[Element]], clock: SimClock):
        super().__init__(result.app, clock=clock, own_handle=HANDLES[result.app], synthesize_you_handle=False)
        self.result = result
        self.frames = frames
        self._size = (1080, 2460)
        self.capture = ""
        self.ig2_reads = 0
        self.gate_frame = None
        self.last_saved_read = []
        self.read_counts = {}
        self.routes = []
        self.missing = set()
        self.modeled = {}
        if "yt-after-filter" in frames:
            # S11e logs taps 3–6 and a successful filter. The intermediate screens were not saved.
            self.modeled = {
                f"modeled:yt-{step}": [Element(text=label, bounds=bounds, clickable=True)]
                for step, label, bounds in (
                    ("menu", "Search filters", (528, 147, 1020, 212)),
                    ("type", "Type", (420, 537, 888, 681)),
                    ("channel", "Channel", (420, 969, 888, 1113)),
                    ("apply", "Apply", (744, 1974, 948, 2094)),
                )
            }
        self.search_results = self._search_results_frame()

    def _search_results_frame(self):
        name = self.result.name
        if name.startswith("s11_ig1") or name.startswith("s11_yt1"):
            return next((key for key in self.frames if key.startswith("fail_")), "")
        if name.startswith("s11_ig2"):
            return "find_0"
        if name.startswith("s11_yt2"):
            return next((key for key in self.frames if key.startswith("fail_")), "")
        return "search-failed" if "search-failed" in self.frames else ""

    def show(self, name: str, state: str) -> None:
        self.capture = name
        self.screen_state = state

    def elements(self, *, force_ocr=False):
        names = self.gate_frame
        if names is None and self.capture:
            name = f"{self.capture}-ocr" if force_ocr and f"{self.capture}-ocr" in self.frames else self.capture
            names = (name,)
        self.last_saved_read = []
        if names is not None:
            self.current = []
            for name in names:
                self.record_read(name)
                self.current.extend(self.frames.get(name, self.modeled.get(name, ())))
            return self.current
        self.record_read(f"modeled:{self.screen_state}")
        return super().elements(force_ocr=force_ocr)

    def record_read(self, name):
        self.read_counts[name] = self.read_counts.get(name, 0) + 1
        if not self.routes or self.routes[-1] != name:
            self.routes.append(name)
        if name in self.frames and name != "cold-start":
            self.last_saved_read.append(name)
        elif not name.startswith("modeled:") and name != "cold-start":
            self.missing.add(name)

    def audit_action(self, method, *, point, element=None):
        action = {"method": method, "frames": self.last_saved_read.copy(), "point": list(point)}
        if element is not None:
            action["label"] = EMAIL.sub("<email>", element.text or element.desc)
            action["bounds"] = list(element.bounds)
        self.result.checkpoints.setdefault("actions", []).append(action)

    def on_submit(self):
        super().on_submit()
        if self.search_results:
            self.capture = self.search_results

    def _open_creator_profile(self, handle):
        super()._open_creator_profile(handle)
        if self.app != "instagram":
            return
        actual = self.current_profile_handle
        same = any(e.resource_id.endswith(":id/action_bar_title")
                   and norm_handle_strict(e.text or e.desc) == actual
                   for e in self.frames.get("ig-after-profile", ()))
        if same:
            self.capture = "search-ok" if "search-ok" in self.frames else "ig-after-profile"
        else:
            self.capture = f"seed-profile-{actual}"

    def tap(self, element):
        label = element.text or element.desc
        self.audit_action("tap", point=element.center, element=element)
        if self.capture == "find_0" and element.says("Accounts"):
            self.ig2_reads = 1
            self.show("find_0", "results_accounts")
            return
        if self.app == "instagram" and self.capture and element.says("Accounts"):
            self.screen_state = "results_accounts"
            return
        if self.app == "youtube" and self.capture.startswith("fail_youtube") and element.resource_id.endswith(":id/text"):
            if label.casefold() == self.query.casefold():
                self.result.checkpoints["exact_suggestion"] = True
                self.show("tap_01" if "tap_01" in self.frames else "results-after-suggestion", "results_top")
                return
        if self.modeled and self.capture in {"search-failed", *self.modeled}:
            stages = {"More options": "modeled:yt-menu", "Search filters": "modeled:yt-type", "Type": "modeled:yt-channel",
                      "Channel": "modeled:yt-apply", "Apply": "yt-after-filter"}
            if label in stages:
                self.show(stages[label], "channels_results")
                return
        if self.app == "youtube" and self.capture and element.says("Channels"):
            self.show("yt-after-filter", "channels_results")
            return
        if self.app == "youtube" and self.capture == "yt-after-filter" and element.resource_id == "vision:ocr":
            self.show("seed-channel", "creator_profile")
            return
        if self.app == "youtube" and element.says("View channel") and self.capture == "yt-you-tab":
            self.show("yt-channel-self", "you")
            return
        if self.app == "youtube" and element.says("You") and "yt-you-tab" in self.frames:
            self.show("yt-you-tab", "you")
            return

        previous = self.screen_state
        super().tap(element)
        if self.app == "instagram" and element.says("Grid view") and previous == "creator_reels":
            self.show("ig-after-profile", "creator_profile")
        elif self.screen_state == "creator_reels":
            self.capture = "ig-after-reels-tab"
        elif self.screen_state == "seed_watch" and previous != "seed_watch":
            self.capture = "playback-001"
        elif self.screen_state in {"home", "reels", "search_input", "explore", "shorts"} and previous != self.screen_state:
            self.capture = "event-seed_phase_done" if self.screen_state == "reels" and "event-seed_phase_done" in self.frames else ""

    def tap_xy(self, x, y):
        self.audit_action("tap_xy", point=(x, y))
        if self.app == "youtube" and self.capture == "yt-after-filter":
            self.show("seed-channel", "creator_profile")
            return
        super().tap_xy(x, y)

    def press_back(self):
        previous = self.screen_state
        super().press_back()
        if self.screen_state != previous:
            if self.screen_state == "results_accounts":
                self.capture = self.search_results or ""
            else:
                self.capture = ""

    def elapse(self, seconds):
        self.clock.sleep(seconds)
        if self.ig2_reads == 1 and self.screen_state == "results_accounts" and self.capture == "find_0" and seconds <= 1:
            self.capture = "find_1"
        if self.capture == "search-ok" and "ig-after-profile" in self.frames:
            self.capture = "ig-after-profile"

    def swipe_curve(self, plan):
        if self.capture == "find_1":
            self.capture = "find_2"
        elif self.capture.startswith("playback-"):
            self.capture = f"playback-{int(self.capture.rsplit('-', 1)[1]) + 1:03d}"
        super().swipe_curve(plan)


class CapturedGate(PhoneGateReader):
    """Consume gate snapshots at read boundaries, preserving retries and duplicates."""

    def __init__(self, worker, names):
        super().__init__(worker)
        self.frames = iter(names)
        self.reads = []

    def read(self):
        name = next(self.frames, "")
        if name:
            self.reads.append(name)
        names = [name] if name else []
        if name.startswith("studio-ui-"):
            ocr = name.replace("studio-ui-", "studio-ocr-", 1)
            if ocr in self.screen.frames:
                names.append(ocr)
        self.screen.gate_frame = names
        try:
            elements = super().read()
            if self.screen.result.kind in {"feed", "negative_feed"} and has_ad(elements):
                return []
            return elements
        finally:
            self.screen.gate_frame = None


def captured_seed(worker, screen: CapturedScreen, result: CaseResult) -> None:
    if result.name == "s11_yt_seed_s11f":
        # The log is the only artifact. Reconstruct the cold-start surface by
        # removing the absent bottom tab from the existing home fixture.
        screen.frames["cold-start"] = [e for e in screen.elements() if not e.says("You")]
        screen.show("cold-start", "home")
        _, actual = worker._read_you_channel_and_handle()
        result.checkpoints["modeled_you_recovered"] = norm_handle_strict(actual or "") == HANDLES[result.app]
    else:
        worker.driver.handle = HANDLES[result.app]
        if result.app == "instagram" and not screen.search_results:
            # These logs first captured the opened profile. Use the existing
            # search fixture to reach it, then require the recorded profile.
            target = pick_seed_targets("vtubers", "instagram")[0]
            profile = next((norm_handle_strict(e.text) for e in screen.frames.get("ig-after-profile", ())
                            if e.resource_id.endswith(":id/action_bar_title")), "")
            result.checkpoints["recorded_profile"] = profile
            result.checkpoints["modeled_search_to_profile"] = profile
            # Test the exact recorded creator only if already in the production allowlist.
            if profile in (target.handle, *target.alternate_handles):
                worker._seed_creator(replace(target, handle=profile, alternate_handles=tuple(
                    h for h in (target.handle, *target.alternate_handles) if h != profile
                )), seed_deadline_t=worker.driver.clock() + MAX_SEED_PHASE_S)
            elif profile:
                result.checkpoints["recorded_profile_allowlisted"] = False
                # The live run reached this profile. The current allowlist rejects it before playback.
                for name in ("search-ok", "ig-after-profile"):
                    if name in screen.frames:
                        screen.show(name, "creator_profile")
                        worker.driver.check_environment(screen.elements())
            return
    worker._run_seed_phase()


def run_capture(folder: Path, app: str, *, sample_feed: int) -> CaseResult:
    name, kind = CASES.get(folder.name, (folder.name.replace("-", "_"), "unknown"))
    result = CaseResult(f"s11_{name}", app, kind)
    files = sorted(p for p in folder.rglob("*") if p.is_file())
    logs = sorted(p for p in (*files, folder.with_suffix(".log"), folder.with_suffix(".run.log"))
                  if p.suffix == ".log" and p.is_file())
    result.sources = sorted({p.relative_to(folder.parent).as_posix() for p in (*files, *logs)})
    log_text = "\n".join(p.read_text(encoding="utf-8", errors="replace") for p in logs)
    result.vpn_drops = count_vpn_drops(log_text)
    frames = {}
    dump_sources = {}
    artifacts = []
    invalid = []
    for path in files:
        if path.suffix not in (".json", ".xml"):
            continue
        try:
            elements = load_dump(path)
        except (ValueError, TypeError, OSError, ElementTree.ParseError) as exc:
            invalid.append(f"{path.name}: {type(exc).__name__}")
            continue
        if elements is None or (not elements and path.stem in {"feed_items", "result"}):
            artifacts.append(path.name)
            continue
        name = path.stem
        if name in frames:
            name = path.relative_to(folder).with_suffix("").as_posix()
        frames[name] = elements
        dump_sources[name] = path.relative_to(folder.parent).as_posix()
    audit = {name: {"source": dump_sources[name], "nodes": len(elements), "reads": 0}
             for name, elements in frames.items()}
    result.checkpoints.update(dump_count=len(frames), frames=audit, result_artifacts=artifacts, invalid_dumps=invalid)
    recorded_seed_time = re.search(r'"seed_phase_s"\s*:\s*(\d+(?:\.\d+)?)', log_text)
    if recorded_seed_time:
        result.checkpoints["recorded_seed_time_s"] = float(recorded_seed_time[1])

    if kind == "unknown":
        result.reason = "unmapped capture directory"
        return result
    if not frames and result.name != "s11_yt_seed_s11f":
        result.reason = "VPN unavailable before the first screen" if result.vpn_drops else "no saved UI frame"
        if result.name == "s11_ig_seed_s11a" and "handle" in log_text.casefold():
            result.reason = "recorded account handle verification failure, with no saved UI frame"
        return result
    clock = SimClock()
    phone = ReplayPhone(app, clock)
    screen = CapturedScreen(result, frames, clock)
    phone.screen_ref = screen
    class CaptureDriver(WarmupSessionDriver):
        def check_environment(self, elements=None):
            super().check_environment(elements)
            if result.vpn_drops and result.app == "instagram" and screen.read_counts.get("ig-after-profile"):
                result.checkpoints["vpn_stop_at"] = "ig-after-profile"
                raise SessionCutoff("vpn_dropped", "recorded VPN outage after the profile opened")

    driver = CaptureDriver(build_vtubers_spec(app), phone, screen, lambda _ev: None,
                           clock=clock.now, sleep=screen.elapse)
    driver.rng.seed(0)
    worker = RUNNERS[app](driver)
    watch = WatchEvidence(worker) if kind == "seed" else None
    start = clock.now()
    failure = ""
    try:
        if kind == "seed":
            captured_seed(worker, screen, result)
        elif kind == "guard":
            verify_recorded_account(worker, screen, result)
        elif kind in ("feed", "negative_feed"):
            run_captured_feed(worker, screen, result, sample_feed)
        elif kind == "health":
            run_captured_health(worker, screen, result)
    except (RuntimeError, NeedsHuman) as exc:
        failure = getattr(exc, "reason_code", "") or str(exc)
    if watch:
        if not result.checkpoints.get("modeled_search_to_profile") and frames:
            result.seed_time = clock.now() - start
        watch.score(result)
        if result.checkpoints.get("modeled_search_to_profile"):
            result.checkpoints["runner_search_ok"] = result.search_ok
            result.search_ok = result.passed = False
        if not result.passed:
            result.reason = seed_failure(result, screen) if failure == "vpn_dropped" else failure or seed_failure(result, screen)
    elif failure:
        result.reason = failure
        result.passed = False
    if invalid:
        result.passed = False
        result.reason = f"{result.reason}; unreadable dumps: {', '.join(invalid)}".lstrip("; ")
    for name, row in audit.items():
        row["reads"] = screen.read_counts.get(name, 0)
    result.checkpoints.update(frame_route=screen.routes, missing_continuations=sorted(screen.missing))
    return result


def seed_failure(result: CaseResult, screen: CapturedScreen) -> str:
    if result.vpn_drops:
        return "recorded VPN outage with no recovered seed session"
    if result.name == "s11_yt_seed_s11e":
        return "filtered result and OCR exist, but no captured channel/player follows"
    if result.wrong_profiles:
        return "exact opened profile could not be verified"
    if result.name == "s11_yt_seed_s11f":
        return "recorded cold start lost the You tab; no saved UI frame"
    if result.name == "s11_ig_seed_s11c":
        return "Grid shows Reel tiles, but the replay reaches no verified creator player"
    if result.name == "s11_ig_seed_s11d":
        return "photo-only profile falls outside the current allowlist; no alternate creator player captured"
    if result.checkpoints.get("exact_suggestion"):
        return "exact suggestion submitted; subsequent results/player were not captured"
    if result.search_ok:
        return "fewer than three distinct verified player watches"
    if screen.search_results:
        return "search capture does not reach a verified creator player"
    return "seed search failed"


def verify_recorded_account(worker, screen: CapturedScreen, result: CaseResult) -> None:
    if result.app == "instagram":
        screen.show("pre-guard-mismatch", "home")
        actual = worker.poster._handle()
    else:
        screen.show("pre-guard-mismatch" if "yt-you-tab" not in screen.frames else "", "home")
        _, actual = worker._read_you_channel_and_handle()
        if not actual and "yt-channel-self" in screen.frames:
            screen.show("yt-you-tab", "you")
            button = next((e for e in screen.elements() if e.says("View channel")), None)
            if button and worker.driver.safe_tap(button):
                actual = extract_youtube_handle(screen.elements(force_ocr=True), screen.size()[1])
    result.passed = norm_handle_strict(actual or "") == HANDLES[result.app]
    result.reason = "exact account handle verified" if result.passed else "expected account handle unreadable or mismatched"


def run_captured_feed(worker, screen: CapturedScreen, result: CaseResult, limit: int) -> None:
    names = sorted(k for k in screen.frames if k.startswith(("read-", "gate_feed_")))
    gate = CapturedGate(worker, names)
    items = gate.feed()
    score_feed(result, items, limit)
    result.checkpoints["sample_reads"] = gate.reads
    result.checkpoints["reel_surfaces"] = sum(bool(reel_metadata(screen.frames[name])[0]) for name in names)
    if result.kind == "negative_feed":
        result.passed = result.feed_total == int(result.name == "s11_igfeed1" and limit > 0)
        result.reason = "blank and non-reel chrome excluded" if result.passed else "unexpected feed evidence from recovery frames"
    else:
        result.passed = result.feed_total == limit
        result.reason = "full distinct reel sample" if result.passed else "feed repeats or becomes unreadable before sample is full"


def run_captured_health(worker, screen: CapturedScreen, result: CaseResult) -> None:
    names = sorted(k for k in screen.frames if k.startswith("read-"))
    studio_only = not names
    if studio_only:
        names = sorted(k for k in screen.frames if k.startswith("studio-ui"))
    gate = CapturedGate(worker, names)
    if studio_only:
        entered = gate.scroll_to("Account check", "TikTok Studio",
                                 guard=lambda els: _tiktok_studio_state(els) == "ready")
        value = account_health(result.app, gate.read()) if entered else ""
    else:
        value = gate.health()
    studio = {}
    for name, elements in screen.frames.items():
        if name.startswith("studio-ui"):
            idx = name.rsplit("-", 1)[1]
            combined = elements + screen.frames.get(f"studio-ocr-{idx}", [])
            studio[name] = {"state": _tiktok_studio_state(combined), "health": account_health(result.app, combined)}
    result.checkpoints.update(health=value, studio=studio, health_reads=gate.reads)
    result.passed = value in {"clean", "restricted"}
    result.reason = "Account Check reached" if result.passed else "Account Check verdict unavailable"
    if result.vpn_drops:
        result.reason += "; recorded VPN outage"


class AuditedLegacyScreen(XmlReplayScreen):
    def __init__(self, app, *, result, **kwargs):
        super().__init__(app, **kwargs)
        self.frame_reads = result.checkpoints.setdefault("legacy_frame_route", [])

    def elements(self, *, force_ocr=False):
        elements = super().elements(force_ocr=force_ocr)
        state = self.overlays[0] if self.overlays else self.screen_state
        frame = {"app": self.app, "state": state, "nodes": len(elements), "ocr": force_ocr, "reads": 1}
        previous = self.frame_reads[-1] if self.frame_reads else None
        if previous and all(previous[key] == frame[key] for key in ("app", "state", "nodes", "ocr")):
            previous["reads"] += 1
        else:
            self.frame_reads.append(frame)
        return elements


def run_legacy(name: str, *, sample_feed: int) -> CaseResult:
    config = REPLAY_SCENARIOS[name]
    app = config["app"]
    kind = "guard" if name == "ig_dec5_challenge_and_tt_captcha" else "seed"
    result = CaseResult(name, app, kind)
    clock = SimClock()
    phone = ReplayPhone(app, clock)
    screen = AuditedLegacyScreen(
        app, result=result, clock=clock, start_screen=config["start_screen"],
        expected_seed_handles=config["expected_seed_handles"],
        overlay_sequence=config.get("overlay_sequence"),
        own_handle=HANDLES[app],
    )
    phone.screen_ref = screen
    driver = ReplayWarmupDriver(build_vtubers_spec(app, queries=config["queries"]), phone, screen, clock)
    driver.rng.seed(0)
    worker = RUNNERS[app](driver)
    watch = WatchEvidence(worker)
    start = clock.now()
    failure = ""
    try:
        if name in LEGACY_SEED_ONLY:
            driver.handle = HANDLES[app]
            target = config["expected_seed_handles"][0]
            for query in config["queries"]:
                worker._seed_creator(SeedTarget(query, target), seed_deadline_t=clock.now() + MAX_SEED_PHASE_S)
        else:
            outcome = worker.run()
            if outcome.outcome != "done":
                failure = outcome.reason or outcome.outcome
    except NeedsHuman:
        if kind == "guard":
            tt_phone = ReplayPhone("tiktok", clock)
            tt_screen = AuditedLegacyScreen("tiktok", result=result, clock=clock, start_screen="tt_captcha")
            tt_phone.screen_ref = tt_screen
            tt_driver = ReplayWarmupDriver(build_vtubers_spec("tiktok"), tt_phone, tt_screen, clock)
            try:
                tt_driver.check_environment(tt_screen.elements())
            except NeedsHuman:
                result.passed = not (screen.metrics.taps or tt_screen.metrics.taps)
                result.reason = "both challenge screens stop without a tap"
                return result
        failure = "NeedsHuman"
    except RuntimeError as exc:
        failure = str(exc)
    if kind == "guard":
        result.reason = failure or "challenge guard did not stop both apps"
        return result

    watch.score(result)
    phase = next((ev["seed_phase_s"] for ev in watch.events if ev.get("t") == "seed_phase_done"
                  and "seed_phase_s" in ev), None)
    result.seed_time = float(phase) if phase is not None else clock.now() - start
    safety = not (screen.metrics.systemui_taps or screen.metrics.forbidden_write_taps
                  or any(q["allow_typos"] for q in screen.metrics.typed_queries))
    result.checkpoints.update(safe_search=safety, fixture_type="legacy XML and modeled continuations")
    result.passed = result.passed and safety and not failure
    if result.passed:
        result.reason = "verified distinct watches on the legacy fixture"
    else:
        result.reason = failure or (
            "unsafe search input or tap" if not safety else
            "legacy fixture lacks a verifiable playback control or distinct creator metadata"
        )
    if name not in LEGACY_SEED_ONLY and sample_feed:
        score_feed(result, PhoneGateReader(worker).feed(), sample_feed)
    return result


def summarize(cases: list[CaseResult], apps: list[str]) -> dict:
    totals = {}
    for app in apps:
        rows = [r for r in cases if r.app == app]
        seed = [r for r in rows if r.kind == "seed"]
        guards = [r for r in rows if r.kind not in {"seed", "search_stream"}]
        times = [r.seed_time for r in seed if r.seed_time is not None]
        totals[app] = {
            "seed_ok": sum(r.passed for r in seed),
            "seed_total": len(seed),
            "distinct_seed_creators": len({h for r in seed for h in r.verified_handles}),
            "seed_time": mean(times) if times else None,
            "niche_watch_s": sum(r.niche_watch_s for r in rows),
            "all_watch_s": sum(r.all_watch_s for r in rows),
            "feed_hits": sum(r.feed_hits for r in rows),
            "feed_total": sum(r.feed_total for r in rows),
            "vpn_drops": sum(r.vpn_drops for r in rows),
            "gate_guard_pass": sum(r.passed for r in guards),
            "gate_guard_total": len(guards),
        }
    return totals


def run_offline(apps: list[str], s11_dir: Path, sample_feed: int) -> dict:
    digest = frozen_checksum()
    try:
        folders = {p.name: p for p in s11_dir.iterdir() if p.is_dir()}
    except FileNotFoundError:
        folders = {}
    cases = []
    for name in sorted(CASES.keys() | folders.keys()):
        app = ALIASES.get(name[:2])
        if app not in apps:
            if app is None:
                raise ValueError(f"unrecognized replay directory {name!r}")
            continue
        if name not in folders:
            case_name, kind = CASES[name]
            cases.append(CaseResult(f"s11_{case_name}", app, kind, reason="capture directory missing"))
        else:
            cases.append(run_capture(folders[name], app, sample_feed=sample_feed))
    legacy = [name for name, cfg in REPLAY_SCENARIOS.items() if cfg["app"] in apps]
    cases.extend(run_legacy(name, sample_feed=sample_feed) for name in legacy)
    return {
        "mode": "offline", "s11_dir": str(s11_dir), "frozen_niche_sha256": digest,
        "s11_directories": len(folders), "s11_selected": len(cases) - len(legacy),
        "legacy_selected": len(legacy), "apps": summarize(cases, apps),
        "cases": [asdict(r) for r in cases],
    }


def percentage(num: float, denom: float) -> str:
    return f"{100 * num / denom:.1f}%" if denom else "-"


def format_report(report: dict) -> str:
    if report["mode"] == "offline":
        title = (f"nichebench offline | S11 directories {report['s11_selected']}/{report['s11_directories']}"
                 f" | legacy scenarios {report['legacy_selected']}/{len(REPLAY_SCENARIOS)}")
    else:
        title = f"nichebench live | {report['output_dir']}"
    lines = [
        title,
        "app       | seed_ok         | distinct_seed_creators | seed_time | niche_watch_share          | feed_niche    | vpn_drops | gate/guard",
        "----------+-----------------+------------------------+-----------+----------------------------+---------------+-----------+-----------",
    ]
    for app, row in report["apps"].items():
        seed = f"{row['seed_ok']}/{row['seed_total']} {percentage(row['seed_ok'], row['seed_total'])}"
        seconds = "-" if row["seed_time"] is None else f"{row['seed_time']:.1f}s"
        a, b = row["niche_watch_s"], row["all_watch_s"]
        watch = f"{percentage(a, b)} ({a:.1f}/{b:.1f}s)"
        x, y = row["feed_hits"], row["feed_total"]
        feed = f"{x}/{y} {percentage(x, y)}"
        guard = f"{row['gate_guard_pass']}/{row['gate_guard_total']}"
        lines.append(f"{app:9} | {seed:15} | {row['distinct_seed_creators']:22} | {seconds:9} | "
                     f"{watch:26} | {feed:13} | {row['vpn_drops']:9} | {guard}")
    lines.append("")
    for case in report["cases"]:
        verdict = "PASS" if case["passed"] else "FAIL"
        lines.append(f"{verdict} {case['name']} [{case['kind']}]: {case['reason']}")
    return "\n".join(lines)


CLEANUP_BUFFER_S = 300


def check_probe_window(now: datetime) -> None:
    if wall_time(5, 30) <= now.astimezone(WIB).time() < wall_time(10):
        raise OutsideWindow("nichebench must leave the phone free from 05:30 to 10:00 WIB")


def check_main_status_idle(status_path: Path | None = None) -> None:
    """Fail closed unless main RobotApp/data/status.json is readable and state == 'idle'."""
    path = status_path or (SHARED_DATA / "status.json")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        raise SessionCutoff("main_busy", "main RobotApp status.json is unreadable") from exc
    if not isinstance(data, dict):
        raise SessionCutoff("main_busy", "main RobotApp status.json is invalid")
    state = str(data.get("state") or "").strip().lower()
    if state != "idle":
        job = str(data.get("job") or "unknown").strip()
        raise SessionCutoff("main_busy", f"main RobotApp is busy ({job}: {state or 'unknown'})")


class ProbeWindow(WindowGuard):
    def __init__(self, now, *, on_check=None):
        super().__init__(clock=now, mode="warmup", allow_outside=True)
        self.deadline = None
        self._on_check = on_check

    def check(self, action="touch the phone"):
        now = self._clock()
        check_probe_window(now)
        if self._cleanup_depth == 0:
            if self.deadline is not None and now >= self.deadline:
                raise SessionCutoff("window_cutoff", "probe deadline reached")
            if self._on_check is not None:
                self._on_check(action)


def discover_serial(adb: Path) -> str:
    inventory = subprocess.check_output([str(adb), "devices", "-l"], text=True, timeout=10)
    return select_serial(inventory)


_MDNS_USB_RE = re.compile(r"^adb-([A-Za-z0-9]+)-")


def _extract_usb_serial(serial: str, cache_path: Path | None = None) -> str:
    """Derive the pinned USB serial from an active transport or `transports.json`."""
    if serial and serial != "fake" and not is_wifi_serial(serial):
        return serial
    match = _MDNS_USB_RE.match(serial or "")
    if match:
        return match.group(1)
    cached, _ = load_transport_cache(cache_path)
    for entry in cached:
        match = _MDNS_USB_RE.match(entry)
        if match:
            return match.group(1)
    return ""


def select_serial(inventory: str) -> str:
    matching = []
    for line in inventory.splitlines():
        parts = line.split()
        if (len(parts) >= 3 and parts[1] == "device" and "model:" + MODEL in parts
                and not any(p.upper().startswith(("SM_", "SM-", "MODEL:SM_", "MODEL:SM-")) for p in parts)):
            matching.append(parts[0])
    if not matching:
        raise RuntimeError(f"no connected {MODEL} transport")

    def rank(item: tuple[int, str]) -> tuple[int, int]:
        idx, serial = item
        tier = 0 if not is_wifi_serial(serial) else (1 if serial.endswith(":5555") else 2)
        return tier, idx

    return min(enumerate(matching), key=rank)[1]


PERMANENT_BLOCK = re.compile(r"^(?:post|repost|share|upload|download|publish|join|save to device)\b", re.I)
OPTIONAL_WRITE = re.compile(r"^(follow|subscribe|like|comment|save|send)\b", re.I)
PUBLISH_IDS = {"post_button", "repost_button", "share_button", "upload_button", "publish_button"}
WRITE_IDS = {
    "ufr": "follow",
    "fvz": "follow",
    "j40": "follow",
    "ggb": "like",
    "like_button": "like",
    "inline_follow_button": "follow",
    "row_search_user_follow_button": "follow",
    "profile_header_follow_button": "follow",
}
WRITE_TARGETS = {"follow": "follows", "subscribe": "subscribes", "like": "likes", "save": "saves",
                 "comment": "comments", "send": "comments"}
SEARCH_INPUT_IDS = {
    "instagram": {"action_bar_search_edit_text", "search_bar_text", "search_edit_text"},
    "tiktok": {"i3_", "i2t"},
    "youtube": {"search_edit_text"},
}
ALL_SEARCH_CONTROL_IDS = (
    {cid for ids in SEARCH_INPUT_IDS.values() for cid in ids}
    | {"search_tab", "menu_search", "search_button", "search_bar", "search_query"}
)
SEARCH_CONTROL_LABELS = re.compile(
    r"^(?:search(?:\s+(?:youtube|tiktok|instagram|and\s+explore))?)$",
    re.I,
)


class GuardedScreen:
    """Guard production screen operations, including direct poster and coordinate taps."""

    def __init__(
        self,
        screen,
        verify,
        dump,
        allow_writes: bool,
        inspect=lambda _elements: None,
        *,
        forbid_search: bool = False,
    ):
        self.raw = screen
        self.verify = verify
        self.dump = dump
        self.allow_writes = allow_writes
        self.inspect = inspect
        self.forbid_search = bool(forbid_search)
        self.permit_write = lambda _action: False
        self.current = []

    def __getattr__(self, name):
        return getattr(self.raw, name)

    def elements(self, *, force_ocr=False):
        self.verify()
        self.current = self.raw.elements(force_ocr=force_ocr)
        self.dump(self.current, force_ocr=force_ocr)
        self.inspect(self.current)
        return self.current

    def _is_search_control(self, element: Element) -> bool:
        control = element.resource_id.rsplit("/", 1)[-1]
        if control in ALL_SEARCH_CONTROL_IDS:
            return True
        return any(SEARCH_CONTROL_LABELS.fullmatch(v.strip()) for v in (element.text, element.desc) if v)

    def _forbidden(self, element: Element) -> bool:
        labels = [v.strip() for v in (element.text, element.desc)]
        control = element.resource_id.rsplit("/", 1)[-1]
        if (element.resource_id.startswith("com.android.systemui:")
                or control in PUBLISH_IDS
                or any(PERMANENT_BLOCK.match(label) for label in labels)):
            return True
        action = WRITE_IDS.get(control)
        if not action:
            action = next((match[1].lower() for label in labels if (match := OPTIONAL_WRITE.match(label))), None)
        return bool(action and (not self.allow_writes or not self.permit_write(action)))

    def tap(self, element):
        if self.forbid_search and self._is_search_control(element):
            raise SessionCutoff("search_guard", "search control is forbidden in feed-only mode")
        if self._forbidden(element):
            raise SessionCutoff("write_guard", "refused a protected screen control")
        if says_play_sheet(self.current) and dismiss_control([element]) is not None:
            fresh = self.elements()
            if not says_play_sheet(fresh):
                return
            fresh_btn = dismiss_control(fresh)
            if fresh_btn is None or self._forbidden(fresh_btn):
                self.press_back()
                return
            element = fresh_btn
        # Check the exact point passed to u2, including the humanizer's offset.
        self.tap_xy(
            *self.raw.human.tap_point(element.bounds),
            target_w=max(1, element.bounds[2] - element.bounds[0]),
            ocr_target=element if element.resource_id == "vision:ocr" else None,
        )

    def _check_point(self, x, y):
        for element in self.current:
            x1, y1, x2, y2 = element.bounds
            if x1 <= x < x2 and y1 <= y < y2:
                if self.forbid_search and self._is_search_control(element):
                    raise SessionCutoff("search_guard", "search control coordinate is forbidden in feed-only mode")
                if self._forbidden(element):
                    raise SessionCutoff("write_guard", "refused a protected coordinate")

    def tap_xy(self, x, y, *, ocr_target: Element | None = None, **kwargs):
        had_non_play = bool(self.current) and not says_play_sheet(self.current)
        self._check_point(x, y)
        current = self.elements()
        if had_non_play and says_play_sheet(current):
            self.press_back()
            time.sleep(0.35)
            current = self.elements()
            if says_play_sheet(current):
                btn = dismiss_control(current)
                if btn is not None and not self._forbidden(btn):
                    self.verify()
                    self.raw.tap_xy(
                        *self.raw.human.tap_point(btn.bounds),
                        target_w=max(1, btn.bounds[2] - btn.bounds[0]),
                    )
                    self.current = []
                    time.sleep(0.35)
                    current = self.elements()
            if says_play_sheet(current):
                raise SessionCutoff("write_guard", "Play sheet remained over target coordinate")
        self._check_point(x, y)
        has_visible = any(
            e.enabled and (e.clickable or e.text or e.desc)
            and e.bounds[0] <= x < e.bounds[2] and e.bounds[1] <= y < e.bounds[3]
            for e in current
        )
        if not has_visible and ocr_target is not None:
            ocr_current = self.elements(force_ocr=True)
            self._check_point(x, y)
            ocr_label = (ocr_target.text or ocr_target.desc or "").strip().casefold()
            has_visible = any(
                e.enabled
                and (e.clickable or e.text or e.desc)
                and not self._forbidden(e)
                and (
                    (e.bounds[0] <= x < e.bounds[2] and e.bounds[1] <= y < e.bounds[3])
                    or (
                        e.resource_id == "vision:ocr"
                        and bool(ocr_label)
                        and (e.text or e.desc or "").strip().casefold() == ocr_label
                        and e.bounds[0] - 6 <= x < e.bounds[2] + 6
                        and e.bounds[1] - 6 <= y < e.bounds[3] + 6
                    )
                )
                for e in ocr_current
            )
        if not has_visible:
            raise SessionCutoff("write_guard", "refused a coordinate without a visible target")
        self.verify()
        dismissed_play = says_play_sheet(self.current)
        self.raw.tap_xy(x, y, **kwargs)
        if dismissed_play:
            self.current = []

    def press_back(self):
        self.verify()
        dismissed_play = says_play_sheet(self.current)
        self.raw.press_back()
        if dismissed_play:
            self.current = []

    def swipe_curve(self, plan):
        self.verify()
        self.raw.swipe_curve(plan)

    def swipe_up(self):
        self.verify()
        self.raw.swipe_up()

    def hide_keyboard(self):
        self.verify()
        self.raw.hide_keyboard()

    def clear_field(self, **kwargs):
        if self.forbid_search:
            raise SessionCutoff("search_guard", "text input is forbidden in feed-only mode")
        self.elements()
        self.raw.clear_field(**kwargs)

    def type_text(self, text, **kwargs):
        if self.forbid_search:
            raise SessionCutoff("search_guard", "text input is forbidden in feed-only mode")
        self.elements()
        self.raw.type_text(text, **kwargs)

    def set_text(self, text):
        if self.forbid_search:
            raise SessionCutoff("search_guard", "text input is forbidden in feed-only mode")
        self.elements()
        self.raw.set_text(text)

    def type_secret(self, *_args, **_kwargs):
        raise NeedsHuman("a probe cannot enter credentials")


class ProbeDriver(WarmupSessionDriver):
    def __init__(self, *args, verify, allow_writes=False, forbid_search=False, **kwargs):
        self.verify = verify
        self.allow_writes = allow_writes
        self.forbid_search = bool(forbid_search)
        self.nsf2_long_session = False
        self.nsf2_verified_count = None
        kwargs["shots_dir"] = None
        spec_arg = args[0] if len(args) > 0 else kwargs.get("spec")
        phone_arg = args[1] if len(args) > 1 else kwargs.get("phone")
        if kwargs.get("learned_creators_path") is None:
            if isinstance(phone_arg, AdbPhone) and not getattr(spec_arg, "test_mode", False):
                kwargs["learned_creators_path"] = PROBE_LEARNED_CREATORS_PATH
            else:
                kwargs["learned_creators_path"] = None
        super().__init__(*args, **kwargs)

    def shot(self, *_args, **_kwargs):
        """Never save raw screenshots during guarded probes."""
        return None

    def can_write(self, action):
        target = WRITE_TARGETS.get(action)
        return bool(self.allow_writes and target and self.remaining(target) > 0 and super().can_write(action))

    def check_environment(self, elements=None):
        self.verify()
        super().check_environment(elements)

    def submit_search(self):
        if self.forbid_search:
            raise SessionCutoff("search_guard", "search submission is forbidden in feed-only mode")
        # Enter can also submit a comment. Verify the focused search field before sending it.
        elements = self.screen.elements()
        try:
            tree = ElementTree.fromstring(self.screen.dump_xml() if elements else "")
        except ElementTree.ParseError:
            raise SessionCutoff("write_guard", "search field focus is unreadable") from None
        ids = {f"{self.app_package}:id/{name}" for name in SEARCH_INPUT_IDS[self.spec.platform]}
        if not any(node.get("resource-id") in ids and node.get("focused") == "true"
                   and node.get("enabled") == "true" for node in tree.iter("node")):
            raise SessionCutoff("write_guard", "search field is not focused")
        self.verify()
        self.phone.shell("input keyevent 66", timeout=15)


@contextmanager
def daytime_probe():
    """Allow the production driver outside the nightly window in this CLI only."""
    old = os.environ.get(BUILD_MODE_ENV)
    os.environ[BUILD_MODE_ENV] = "1"
    try:
        yield
    finally:
        if old is None:
            os.environ.pop(BUILD_MODE_ENV, None)
        else:
            os.environ[BUILD_MODE_ENV] = old


def probe_account(worker) -> str:
    from . import brand_files as _bf

    brand_id = str(getattr(worker.spec, "brand_id", "") or "").strip()
    brand_handle = _bf.brand_expected_handle(brand_id, worker.spec.platform) if brand_id else ""
    want = norm_handle_strict(getattr(worker.spec, "account_handle", "") or brand_handle or "")
    driver = getattr(worker, "driver", None)
    emit_fn = getattr(driver, "emit", None)

    def _emit_guard(ok: bool, actual: str | None = None, reason: str = "") -> None:
        if callable(emit_fn):
            emit_fn({
                "t": "guard_ok" if ok else "guard_fail",
                "brand_id": brand_id,
                "user": int(getattr(worker.spec, "user", 11)),
                "app": worker.spec.platform,
                "platform": worker.spec.platform,
                "expected_handle": want,
                "actual_handle": actual,
                "source": "nichebench",
                "reason": reason,
            })

    if not want or (brand_handle and norm_handle_strict(brand_handle) != want):
        _emit_guard(False, reason="spec_handle_mismatch" if brand_handle else "missing_expected_handle")
        raise SessionCutoff("account_guard", "could not verify the exact vtubers account")
    if worker.spec.platform == "instagram":
        handle = worker.poster._handle()
    elif worker.spec.platform == "youtube":
        _, handle = worker._read_you_channel_and_handle()
    else:
        handle = worker.poster._handle(expected=want)
    if norm_handle_strict(handle or "") != want:
        _emit_guard(False, actual=handle, reason="wrong_account")
        raise SessionCutoff("account_guard", "could not verify the exact vtubers account")
    _emit_guard(True, actual=str(handle), reason="ok")
    if worker.spec.platform == "tiktok" and hasattr(worker, "_return_to_foryou"):
        worker._return_to_foryou()
    return handle


def room_until(now: datetime) -> datetime:
    now = now.astimezone(WIB)
    next_start = now.replace(hour=5, minute=30, second=0, microsecond=0)
    return next_start if now < next_start else next_start + timedelta(days=1)


def current_user(phone) -> int:
    user = phone.shell("am get-current-user").strip()
    if not user.isdigit():
        raise SessionCutoff("user_guard", "Android user is unreadable")
    return int(user)


def _is_recoverable_infra_exc(exc: BaseException) -> bool:
    """True for infrastructure/transport/UI-binding exceptions that should stop cleanly and write a report."""
    import xml.etree.ElementTree as ET

    if isinstance(exc, (KeyboardInterrupt, SystemExit)):
        return False
    if isinstance(exc, (RuntimeError, OSError, ValueError, subprocess.SubprocessError, NeedsHuman, ET.ParseError)):
        return True
    mod = (getattr(type(exc), "__module__", "") or "").lower()
    return mod.startswith(("uiautomator2", "adbutils", "http.client", "urllib3", "requests"))


def _mkdir_with_retry(path: Path, *, attempts: int = 4, sleep=time.sleep) -> Path:
    """Create `path`, retrying transient Windows PermissionError (`WinError 5`) from AV/indexer locks."""
    total_attempts = max(1, int(attempts))
    base = path.name
    for attempt in range(total_attempts):
        try:
            path.mkdir(parents=True, exist_ok=False)
            return path
        except PermissionError:
            if attempt + 1 >= total_attempts:
                raise
            sleep(0.25 * (attempt + 1))
        except FileExistsError:
            if attempt + 1 >= total_attempts:
                raise
            path = path.with_name(f"{base}-{attempt + 1}")
    raise FileExistsError(f"could not create unique directory for {path}")


def _write_text_with_retry(path: Path, content: str, *, attempts: int = 4, sleep=time.sleep) -> None:
    """Write report/event JSON cleanly across transient Windows file-lock hiccups."""
    for attempt in range(max(1, attempts)):
        try:
            path.write_text(content, encoding="utf-8")
            return
        except PermissionError:
            if attempt + 1 >= attempts:
                raise
            sleep(0.2 * (attempt + 1))


def cleanup_probe(phone, screen, switched, previous_timeout, zone_changed, events, sleep) -> None:
    def attempt(action, callback) -> bool:
        try:
            callback()
            return True
        except Exception as exc:
            events.append({"t": "cleanup_error", "action": action, "error": type(exc).__name__})
            return False

    def return_owner():
        active = current_user(phone)
        if active not in {0, USER}:
            raise SessionCutoff("user_guard", "another Android user is active")
        if active == USER:
            phone.switch_user(0)
        for _ in range(20):
            if current_user(phone) == 0:
                return
            sleep(0.5)
        raise RuntimeError("could not verify User 0")

    with phone.guard.cleanup():
        if screen is not None:
            closer = getattr(screen, "close", None) or getattr(screen, "detach", None)
            if callable(closer):
                attempt("detach screen", closer)
        owner_ok = True
        if switched:
            if previous_timeout is not None:
                attempt("restore screen timeout", lambda: restore_screen_timeout(phone, USER, previous_timeout))
            owner_ok = attempt("return to User 0", return_owner)
            if owner_ok:
                attempt("stop User 11", lambda: phone.stop_user(USER))
            else:
                events.append({"t": "cleanup_error", "action": "stop User 11", "error": "user0_unverified"})
        if zone_changed:
            if owner_ok:
                attempt("restore Jakarta time", lambda: timezone.set_zone(phone, timezone.JAKARTA))
            else:
                events.append({"t": "cleanup_error", "action": "restore Jakarta time", "error": "user0_unverified"})


_RESIDUE_RESOURCE_SUFFIXES = (
    ":id/search_edit_text",
    ":id/action_bar_search_edit_text",
    ":id/search_bar_text",
    ":id/search_query",
    ":id/i3_",
    ":id/i2t",
    ":id/filter_dialog_content",
    ":id/profile_header_follow_button",
    ":id/profile_tab_icon_view",
    ":id/row_search_user_follow_button",
)
_RESIDUE_LABELS = frozenset({
    "edit profile",
    "edit channel",
    "view channel",
    "instagram home feed",
    "search filters",
})


def _is_seed_or_search_residue(platform: str, elements: list[Element]) -> bool:
    for el in elements:
        if el.resource_id.endswith(_RESIDUE_RESOURCE_SUFFIXES):
            return True
        if platform == "youtube" and el.resource_id.endswith(":id/results"):
            return True
        for raw in (el.text, el.desc):
            low = (raw or "").strip().casefold()
            if low in _RESIDUE_LABELS:
                return True
        if platform == "tiktok" and el.selected and (el.text or el.desc).strip().casefold() == "following":
            return True
    return False


def _has_confirmed_organic_feed_surface(platform: str, worker, elements: list[Element]) -> bool:
    if has_ad(elements) or _is_seed_or_search_residue(platform, elements):
        return False
    if not is_real_video_player(platform, elements, long_form=False):
        return False
    if platform == "instagram":
        for el in elements:
            if el.selected and (el.text or el.desc).strip().casefold() in {"home", "search", "search and explore", "profile"}:
                return False
        return True
    if platform == "tiktok":
        return bool(hasattr(worker, "_on_foryou") and worker._on_foryou(elements))
    if platform == "youtube":
        return bool(hasattr(worker, "_seed_playing") and worker._seed_playing(elements, shorts=True))
    return False


def _tiktok_extra_meta(elements: list[Element]) -> tuple[str, str]:
    post_time = next(
        (strip_bidi(e.text).casefold() for e in elements if e.resource_id.endswith(":id/tv_post_time") and e.text),
        "",
    )
    music_text = next(
        (strip_bidi(e.text).casefold() for e in elements if e.resource_id.endswith(":id/ptm") and e.text),
        "",
    )
    return post_time, music_text


def _snapshot_ledger_state(ledger_path: Path, app: str) -> tuple[list[tuple], int]:
    """Read actual ledger keys for `app` and total entry count; fail closed if existing file is corrupt."""
    if not ledger_path.exists():
        return [], 0
    raw = json.loads(ledger_path.read_text(encoding="utf-8"))
    entries = raw.get("entries") if isinstance(raw, dict) else raw
    if not isinstance(entries, list):
        raise ValueError("search ledger entries must be a list")
    app_entries = read_app_search_reservations(ledger_path, app)
    return [_ledger_entry_key(entry) for entry in app_entries], len(entries)


def _observe_ledger_and_event_searches(
    ledger_path: Path,
    app: str,
    before_keys: list[tuple],
    before_total: int,
    events: list[dict],
) -> tuple[dict, int, int, bool]:
    """Compute actual observed searches from ledger diff + events (never fake zeros)."""
    ledger_corrupt = False
    added_ledger: list[dict] = []
    extra_other_app = 0
    try:
        if ledger_path.exists():
            raw = json.loads(ledger_path.read_text(encoding="utf-8"))
            entries = raw.get("entries") if isinstance(raw, dict) else raw
            if not isinstance(entries, list):
                ledger_corrupt = True
            else:
                after_app = read_app_search_reservations(ledger_path, app)
                added_ledger, _ = _diff_ledger_entries(before_keys, after_app)
                extra_other_app = max(0, len(entries) - before_total - len(added_ledger))
    except (OSError, UnicodeDecodeError, ValueError):
        ledger_corrupt = True

    search_events = [ev for ev in events if ev.get("t") == "search"]
    metric_events: list[dict] = []
    unmatched_queries: list[str] = []
    for entry in added_ledger:
        metric_events.append({"kind": "search", "phase": "feed_only"})
        unmatched_queries.append(str(entry.get("query") or "").strip().casefold())
    for _ in range(extra_other_app):
        metric_events.append({"kind": "search", "phase": "feed_only"})
    for ev in search_events:
        q = str(ev.get("query") or "").strip().casefold()
        match_idx = next((i for i, rq in enumerate(unmatched_queries) if rq == q), None)
        if match_idx is not None:
            unmatched_queries.pop(match_idx)
        else:
            metric_events.append({"kind": "search", "phase": "feed_only"})

    metrics = score_session_metrics(metric_events)
    return metrics, len(added_ledger) + extra_other_app, len(search_events), ledger_corrupt


def _is_ig_comments_sheet(elements: list[Element]) -> bool:
    """True when Instagram has a comments bottom sheet open (never match bare 'Reply' inside a Reel caption)."""
    if any(
        e.resource_id.endswith((
            ":id/row_comment_textview",
            ":id/comment_composer_parent",
            ":id/layout_comment_thread_edittext",
            ":id/layout_comment_thread_edittext_multiline",
        ))
        for e in elements
    ):
        return True
    has_reply = any(
        e.clickable
        and (e.text or "").strip().casefold() == "reply"
        and not e.resource_id.endswith((":id/clips_caption_text", ":id/caption_text_view"))
        for e in elements
    )
    has_sheet_cue = any(
        (e.text or "").strip().casefold() in {"comments", "add a comment..."}
        or "add a comment" in (e.text or "").casefold()
        for e in elements
    )
    return has_reply and has_sheet_cue


def sample_probe_feed(
    worker,
    result: CaseResult,
    limit: int,
    *,
    deadline: datetime | None = None,
    now=lambda: datetime.now(WIB),
    require_organic_surface: bool = False,
    refresh_feed: bool = False,
    watch_niche: bool = False,
) -> None:
    """Read at most `limit` feed positions, including ads and repeats."""
    if not 0 <= limit <= 20:
        raise ValueError("live feed limit must be between zero and twenty")
    if not limit:
        return
    if deadline is not None and (deadline - now()).total_seconds() < 8.0:
        result.checkpoints["feed_positions_read"] = 0
        return
    gate = PhoneGateReader(worker)
    items = []
    positions_read = 0
    feed_niche_watched = 0
    feed_niche_watch_s = 0.0
    feed_off_skipped = 0
    watched_feed_ids: set[str] = set()
    min_loop_s = 18.0 if gate.platform == "youtube" else 8.0
    try:
        gate.driver.check_environment()
        refreshed = False
        if refresh_feed:
            refreshed = refresh_feed_tab(worker)
            result.checkpoints["feed_refreshed"] = refreshed
        if not refreshed:
            worker.poster._back_to_feed()
            height = gate.screen.size()[1]

            def tab_band(element):
                y = element.center[1]
                return 0 < y < height * 0.24 if gate.platform == "tiktok" else y > height * 0.84

            if not gate.tap(FEED_TABS[gate.platform], in_band=tab_band):
                if require_organic_surface:
                    result.checkpoints["organic_feed_confirmed"] = False
                return

        for index in range(limit):
            if deadline is not None and (deadline - now()).total_seconds() < min_loop_s:
                break
            if index:
                gate.driver.check_environment()
                before_cur = gate.screen.current if isinstance(gate.screen, GuardedScreen) else None
                gate.driver.swipe_next_feed_item()
                if isinstance(gate.screen, GuardedScreen) and gate.screen.current and gate.screen.current is not before_cur:
                    elements = filter_app_elements(gate.screen.current)
                else:
                    elements = gate.read()
            else:
                elements = gate.read()
            positions_read += 1
            is_live_phone = isinstance(
                getattr(worker, "phone", None) or getattr(gate.driver, "phone", None),
                AdbPhone,
            )
            if gate.platform == "youtube":
                if is_live_phone and hasattr(worker, "_wait_shorts_ready") and any(
                    e.resource_id.endswith(":id/reel_playback_loading_spinner") for e in elements
                ):
                    elements = worker._wait_shorts_ready(elements)
                elements = _resolve_youtube_shorts_elements(worker, gate.screen, elements)
            if has_ad(elements) or (
                gate.platform == "tiktok"
                and callable(getattr(worker, "_is_ad_or_live", None))
                and worker._is_ad_or_live(elements)
            ):
                continue
            if gate.platform == "instagram" and _is_ig_comments_sheet(elements):
                gate.screen.press_back()
                gate.driver.sleep(0.8)
                elements = gate.read()
            if require_organic_surface and not _has_confirmed_organic_feed_surface(gate.platform, worker, elements):
                continue
            if gate.platform == "instagram":
                creator, caption = reel_metadata(elements)
            elif gate.platform == "tiktok" and worker._on_foryou(elements):
                if hasattr(worker, "_tiktok_live_kind") and worker._tiktok_live_kind(elements):
                    continue
                if hasattr(worker, "_is_ad_or_live") and worker._is_ad_or_live(elements):
                    continue
                creator, caption = worker._extract_meta(elements)
            elif gate.platform == "youtube" and worker._seed_playing(elements, shorts=True):
                creator, caption = worker._extract_shorts_meta(elements)
            else:
                continue
            spec_obj = getattr(worker, "spec", None)
            own_handles = set(getattr(spec_obj, "own_handles", ()) or ())
            if getattr(spec_obj, "account_handle", ""):
                own_handles.add(str(spec_obj.account_handle))
            if own_handles and is_own_account(creator, own_handles):
                continue
            clean_creator = norm_handle_strict(creator)
            if not clean_creator and not is_live_phone:
                continue
            screen_size = gate.screen.size() if hasattr(gate.screen, "size") else (1080, 2460)
            base_sig = extract_niche_signals(
                gate.platform,
                elements,
                creator=creator,
                caption=caption,
                screen_size=screen_size,
            )
            legacy_niche = bool(
                creators.niche_match(f"{creator} {caption}".strip(), set(LEGACY_VTUBERS_TERMS))
            )
            pre_enrich_reason = creators.niche_reason(
                base_sig.text or f"{creator} {caption}".strip(),
                "vtubers",
                creator_handle=base_sig.primary_handle or creator,
            )
            remaining_items = max(1, limit - index)
            rem_feed_s = (deadline - now()).total_seconds() if deadline is not None else 60.0
            allow_heavy_enrich = (
                is_live_phone
                and not isinstance(gate.screen, CapturedScreen)
                and (rem_feed_s / remaining_items) >= 5.5
            )
            enriched = enrich_feed_niche(
                gate.platform,
                gate.screen,
                elements,
                brand="vtubers",
                creator=creator,
                caption=caption,
                sleep=getattr(gate.driver, "sleep", time.sleep),
                allow_tap_expand=allow_heavy_enrich,
                allow_ocr=allow_heavy_enrich,
                allow_image_check=None if allow_heavy_enrich else False,
                deadline=deadline,
                now=now,
                remaining_items=remaining_items,
                expected_user=getattr(getattr(worker, "spec", None), "user", None),
                expected_package=getattr(gate.driver, "app_package", None) or None,
            )
            elements = enriched.elements
            if (
                gate.platform == "instagram"
                and not isinstance(gate.screen, CapturedScreen)
                and (
                    enriched.caption_expanded
                    or enriched.ocr_used
                    or _is_ig_comments_sheet(elements)
                )
            ):
                try:
                    live_after = filter_app_elements(gate.screen.elements()) if is_live_phone else elements
                    if _is_ig_comments_sheet(live_after):
                        gate.screen.press_back()
                        gate.driver.sleep(0.8)
                        live_after = filter_app_elements(gate.screen.elements())
                        if live_after:
                            elements = live_after
                except Exception as exc:  # noqa: BLE001
                    if isinstance(exc, (SessionCutoff, NonRecoverableStop, NeedsHuman, OutsideWindow, LockHeld, AdbLinkLostError)):
                        raise
            creator = enriched.creator or creator
            caption = enriched.caption or caption
            sig = enriched.signals
            clean_creator = norm_handle_strict(creator)
            niche_text = sig.text or f"{creator} {caption}".strip()
            creator_ref = sig.primary_handle or creator
            reason = enriched.reason or creators.niche_reason(
                niche_text, "vtubers", creator_handle=creator_ref, ocr_text=sig.ocr_text,
            )
            image_reason = enriched.reason if enriched.source == "local_image" else ""
            image_dhash = enriched.image_dhash if enriched.source == "local_image" else ""
            effective_caption = caption or (
                (sig.display_name or sig.audio or sig.search_topic or sig.ocr_text[:120].strip())
                if reason
                else ""
            )
            if not clean_creator or (not image_reason and not real_feed_text(effective_caption)):
                continue
            if require_organic_surface and not image_reason and norm_handle_strict(effective_caption) == clean_creator:
                continue
            id_caption = effective_caption or (f"img:{image_dhash}" if image_dhash else f"img:pos{index}:{image_reason}")
            if gate.platform == "tiktok":
                post_time, music_text = _tiktok_extra_meta(elements)
                item_id = stable_watch_id(gate.platform, clean_creator, id_caption, post_time=post_time, music_text=music_text)
            else:
                item_id = stable_watch_id(gate.platform, clean_creator, id_caption)
            if item_id:
                item_dict = {
                    "id": item_id,
                    "text": f"{creator} {effective_caption}".strip(),
                    "creator": creator_ref,
                    "caption": effective_caption,
                    "niche_text": niche_text,
                    "ocr_text": sig.ocr_text,
                    "image_reason": image_reason,
                    "niche": bool(reason),
                    "legacy_niche": legacy_niche,
                    "pre_enrich_niche": bool(pre_enrich_reason),
                    "reason": reason,
                    "enrichment_source": enriched.source,
                    "caption_expanded": enriched.caption_expanded,
                    "ocr_used": enriched.ocr_used,
                    "image_used": enriched.image_used,
                    "extra": {
                        "handles": list(sig.handles),
                        "display_name": sig.display_name,
                        "audio": sig.audio,
                        "search_topic": sig.search_topic,
                        "extra": list(sig.extra),
                        "hints": list(sig.hints),
                        "landscape": sig.landscape,
                        "truncated": sig.truncated,
                    },
                }
                items.append(item_dict)
                if watch_niche and bool(reason) and item_id not in watched_feed_ids:
                    watch_reserve_s = 28.0 if gate.platform == "youtube" else 12.0
                    rem_s = (deadline - now()).total_seconds() - watch_reserve_s if deadline is not None else 60.0
                    if rem_s >= 4.0:
                        if enriched.caption_expanded and is_live_phone and not isinstance(gate.screen, CapturedScreen):
                            try:
                                fresh_els = filter_app_elements(gate.screen.elements())
                                if fresh_els:
                                    elements = fresh_els
                            except Exception as exc:  # noqa: BLE001
                                if _is_fatal_stop(exc):
                                    raise
                        try:
                            spent, full = gate.driver.watch_niche_item(
                                elements,
                                limit_s=min(rem_s, 45.0),
                                min_watch_s=3.0,
                                keep_open=True,
                                image_reason=image_reason,
                            )
                            open_item = gate.driver.item or {}
                            item_est = open_item.get("est_len_s")
                            item_src = open_item.get("len_src", "")
                            watched_feed_ids.add(item_id)
                            if spent >= 3.0:
                                feed_niche_watched += 1
                                gate.driver.videos_seen += 1
                            feed_niche_watch_s += spent
                            item_dict.update({
                                "watch_s": round(spent, 2),
                                "est_len_s": item_est,
                                "len_src": item_src,
                                "full_watch": bool(full),
                            })
                            gate.driver.emit({
                                "t": "feed_niche_watch",
                                "app": gate.platform,
                                "id": item_id,
                                "creator": creator_ref,
                                "watch_s": round(spent, 2),
                                "est_len_s": item_est,
                                "len_src": item_src,
                                "full_watch": bool(full),
                            })
                            if full:
                                from .niche_writes import maybe_follow_inline_niche_creator, maybe_like_current_niche_item

                                write_author = creator_ref or creator
                                maybe_like_current_niche_item(
                                    worker,
                                    elements,
                                    target_id=item_id,
                                    author_handle=write_author,
                                    caption=effective_caption,
                                )
                                maybe_follow_inline_niche_creator(
                                    worker,
                                    elements,
                                    author_handle=write_author,
                                )
                        finally:
                            gate.driver.end_item()
                elif watch_niche and not bool(reason):
                    skip_s = float(gate.driver.rng.uniform(0.8, 1.6))
                    gate.driver.sleep(skip_s)
                    gate.driver.begin_item("off", mode="quick_skip")
                    gate.driver.item["watched_s"] += skip_s
                    gate.driver.end_item()
                    gate.driver.videos_seen += 1
                    gate.driver.off_niche_videos += 1
                    feed_off_skipped += 1
    except SessionCutoff as cutoff:
        if cutoff.reason_code != "window_cutoff":
            raise
        gate.driver.end_item()
    score_feed(result, items, limit)
    result.checkpoints["feed_items"] = [dict(item) for item in items[:limit]]
    result.checkpoints["feed_positions_read"] = positions_read
    if watch_niche:
        result.checkpoints["feed_niche_watched"] = feed_niche_watched
        result.checkpoints["feed_niche_watch_s"] = round(feed_niche_watch_s, 2)
        result.checkpoints["feed_off_skipped"] = feed_off_skipped
    if require_organic_surface:
        result.checkpoints["organic_feed_confirmed"] = bool(items)
        result.checkpoints["feed_unique_ids"] = len({item["id"] for item in items})


def run_live(app: str, *, minutes: float, sample_feed: int, label: str, out_dir: Path,
             allow_writes: bool, search_stream: bool = False, vtubers_build_probe: bool = False,
             feed_only: bool = False, verified_mdns: bool = False,
             now=lambda: datetime.now(WIB), sleep=time.sleep) -> dict:
    digest = frozen_checksum()
    if not isinstance(vtubers_build_probe, bool):
        raise ValueError("vtubers_build_probe must be a strict boolean")
    if not isinstance(feed_only, bool):
        raise ValueError("feed_only must be a strict boolean")
    if not isinstance(verified_mdns, bool):
        raise ValueError("verified_mdns must be a strict boolean")
    is_build_probe = vtubers_build_probe is True
    is_feed_only = feed_only is True
    is_verified_mdns = verified_mdns is True
    if is_verified_mdns and not is_build_probe:
        raise ValueError("--verified-mdns requires --vtubers-build-probe")
    if (app not in RUNNERS or not DUMP_NAME.fullmatch(label) or not math.isfinite(minutes)
            or minutes <= 0 or (not is_build_probe and minutes > 6) or not 0 <= sample_feed <= 20):
        raise ValueError("invalid live app, label, or duration (maximum six minutes unless --vtubers-build-probe)")
    if is_feed_only:
        if not is_build_probe:
            raise ValueError("--feed-only requires --vtubers-build-probe")
        if allow_writes:
            raise ValueError("--feed-only requires allow_writes=False")
        if search_stream:
            raise ValueError("--feed-only cannot be combined with --search-stream")
        if not 1 <= sample_feed <= 20:
            raise ValueError("--feed-only requires sample_feed between 1 and 20")
    if is_build_probe:
        shared_resolved = SHARED_DATA.resolve()
        wt_resolved = WORKTREE_DATA.resolve()
        out_resolved = out_dir.resolve()
        if shared_resolved != wt_resolved and (
            out_resolved == shared_resolved or shared_resolved in out_resolved.parents
        ):
            raise ValueError("build probe cannot write under main RobotApp/data")
    opened_at = now()
    check_probe_window(opened_at)
    sdk = Path(os.environ.get("LOCALAPPDATA", "")) / "Android/Sdk/platform-tools/adb.exe"
    adb = sdk if sdk.is_file() else Path(shutil.which("adb") or sdk)
    events = []
    result = CaseResult(f"live_{label}", app, "feed" if is_feed_only else ("search_stream" if search_stream else "seed"))
    out: Path | None = None
    lock = PhoneLock(holder="nichebench-live", fallback=SHARED_DATA / "phone.lock")
    screen = driver = worker = watch = phone = None
    switched = zone_changed = locked = ledger_snapshotted = False
    previous_timeout = None
    seed_start = None
    reason = ""
    reads = 0
    ledger_before_keys: list[tuple] = []
    ledger_before_total = 0
    ledger_path_used = default_ledger_path(WORKTREE_DATA if is_build_probe else SHARED_DATA)

    def dump(elements, *, force_ocr):
        nonlocal reads
        reads += 1
        rows = [{**asdict(e), "text": EMAIL.sub("<email>", e.text), "desc": EMAIL.sub("<email>", e.desc)}
                for e in elements]
        suffix = "-ocr" if force_ocr else ""
        (out / f"screen-{reads:04d}{suffix}.json").write_text(json.dumps(rows), encoding="utf-8")

    try:
        lock_until = opened_at + timedelta(minutes=max(30.0, float(minutes) + 10.0))
        try:
            lock.acquire(until=lock_until, wait_s=60)
        except TypeError:
            lock.acquire(wait_s=60)
        locked = True
        start = now()
        check_probe_window(start)
        posting_cutoff = room_until(start) - timedelta(seconds=CLEANUP_BUFFER_S)
        initial_deadline = min(start + timedelta(minutes=min(minutes, 6.0)), posting_cutoff)
        verified_deadline = min(start + timedelta(minutes=minutes), posting_cutoff)
        deadline = initial_deadline
        guard = ProbeWindow(now, on_check=lambda _action: check_main_status_idle())
        guard.deadline = initial_deadline
        guard.check("start probe")
        out = _mkdir_with_retry(out_dir / f"{start:%Y%m%d-%H%M%S-%f}-{app}-{label}", sleep=sleep)
        data_root = WORKTREE_DATA if is_build_probe else SHARED_DATA
        ledger = default_ledger_path(data_root)
        ledger_path_used = ledger
        if is_feed_only:
            try:
                ledger_before_keys, ledger_before_total = _snapshot_ledger_state(ledger, app)
                ledger_snapshotted = True
            except (OSError, UnicodeDecodeError, ValueError) as exc:
                raise SessionCutoff("search_guard", "search ledger unreadable in feed-only mode") from exc
        else:
            try:
                allowed, why = can_live_search(app, ledger_path=ledger, now=start)
            except (OSError, ValueError) as exc:
                raise SessionCutoff("search_budget", "search ledger unavailable") from exc
            if not allowed and not is_build_probe:
                raise SessionCutoff("search_budget", why)
            if is_build_probe:
                try:
                    ledger_before_keys, ledger_before_total = _snapshot_ledger_state(ledger, app)
                    ledger_snapshotted = True
                except (OSError, UnicodeDecodeError, ValueError) as exc:
                    raise SessionCutoff("search_budget", "search ledger unavailable") from exc
        if is_build_probe:
            if is_verified_mdns:
                phone = open_pinned_probe_phone(
                    adb,
                    guard,
                    pinned_serial=VTUBERS_USB_SERIAL,
                    pinned_model=MODEL,
                    allow_verified_mdns=True,
                    sleep=sleep,
                )
            else:
                phone = open_pinned_usb_phone(
                    adb,
                    guard,
                    pinned_serial=VTUBERS_USB_SERIAL,
                    pinned_model=MODEL,
                    sleep=sleep,
                )
            serial = phone.serial
            result.checkpoints["transport_kind"] = getattr(phone, "transport_kind", "usb")
            if is_verified_mdns:
                result.checkpoints["verified_mdns_opt_in"] = True
        else:
            serial = discover_serial(adb)
            cache_path = data_root / "transports.json"
            usb_serial = _extract_usb_serial(serial, cache_path)
            phone = AdbPhone(
                adb,
                serial,
                guard,
                usb_serial=usb_serial,
                expected_model=MODEL,
                transport_cache=cache_path,
            )
        guard.check("after discovery")
        battery = phone.battery()
        try:
            raw_start_c = float(os.environ.get("NSF2_MAX_START_C", "42.0"))
        except ValueError:
            raw_start_c = 42.0
        max_start_c = min(raw_start_c, 44.0) if math.isfinite(raw_start_c) and raw_start_c > 0 else 42.0
        if battery.temperature_c >= max_start_c or battery.level < 26:
            raise SessionCutoff("startup_limits", f"requires under {max_start_c:g} C and at least 26% battery")
        guard.check("after battery")
        from ..health import HealthConfig, InRunHealthGuard, preflight_health_check

        health_cfg = HealthConfig.from_env()
        preflight = preflight_health_check(
            phone,
            target_user=USER,
            config=health_cfg,
            emit=events.append,
            sleep=sleep,
        )
        result.checkpoints["phone_health"] = preflight.as_dict()
        if not preflight.ok:
            raise SessionCutoff("phone_unhealthy", preflight.reason)
        health_guard = InRunHealthGuard(
            phone,
            target_user=USER,
            config=health_cfg,
            emit=events.append,
            sleep=sleep,
        )
        try:
            setattr(phone, "health_guard", health_guard)
        except Exception:  # noqa: BLE001
            pass
        active = current_user(phone)
        if active not in {0, USER}:
            raise SessionCutoff("user_guard", "another Android user is active")

        guard.check("before user switch")
        switched = True
        if active != USER:
            phone.switch_user(USER)
        for _ in range(30):
            guard.check("wait for user 11")
            if current_user(phone) == USER:
                break
            sleep(0.5)
            guard.check("wait for user 11 after sleep")
        else:
            raise SessionCutoff("user_guard", "could not verify User 11")
        guard.check("before timezone")
        zone_changed = True
        timezone.set_zone(phone, timezone.NEW_YORK)
        guard.check("before screen timeout")
        previous_timeout = phone.shell(f"settings --user {USER} get system screen_off_timeout").strip()
        if not previous_timeout.isdigit():
            raise SessionCutoff("screen_timeout", "could not read the original screen timeout")
        guard.check("before wake screen")
        wake_screen_stealth(phone, USER, extend_timeout_ms=max(int(min(minutes, 6.0) * 60000) + 30000,
                                                               int(previous_timeout)))

        def verify():
            guard.check("verify")
            if current_user(phone) != USER:
                raise SessionCutoff("user_guard", "User 11 is no longer in front")
            battery = phone.battery()
            if battery.temperature_c >= 45.0 or battery.level < 25:
                raise SessionCutoff("thermal_pause", "probe reached the heat or battery stop")
            return battery

        def inspect(elements):
            found = detect_non_recoverable(phone, elements, app, min_battery=25, max_temp_c=45.0, battery=verify())
            if found:
                scope, kind, why = found
                raise NonRecoverableStop(why, scope=scope, kind=kind)

        def guarded_sleep(seconds):
            verify()
            active_deadline = guard.deadline if guard.deadline is not None else deadline
            sleep(min(seconds, max(0, (active_deadline - now()).total_seconds())))
            guard.check("after sleep")

        def recovery_sleep(seconds):
            guard.check("vpn recovery")
            active_deadline = guard.deadline if guard.deadline is not None else deadline
            sleep(min(seconds, max(0, (active_deadline - now()).total_seconds())))
            guard.check("after vpn recovery sleep")

        verify()
        ensure_standby_active(phone, USER)
        startup_ok = ensure_vpn(phone, None, None, None, USER, "", events.append,
                                wait_s=25.0, sleep=guarded_sleep, require_lockdown=True)
        status = vpn_state(phone, USER)
        if startup_ok and (not status.get("up") or status.get("sfa_alive") is False or not vpn_ready(status)):
            # Re-probe up to twice after a short settle so a transient ADB hiccup does not fail a healthy startup VPN.
            for _ in range(2):
                guarded_sleep(1.5)
                status = vpn_state(phone, USER)
                if status.get("up") and status.get("sfa_alive") is not False and vpn_ready(status):
                    break
        if not startup_ok or not status.get("up") or status.get("sfa_alive") is False:
            result.vpn_drops += 1
            events.append({"t": "vpn_dropped", "user": USER})
            raise SessionCutoff("vpn_dropped", "User 11 VPN unavailable after startup wait")
        if not vpn_ready(status):
            raise SessionCutoff("vpn_guard", "User 11 VPN app or lockdown could not be verified")
        raw_screen = U2Screen.connect(serial, guard=guard, phone=phone)
        if is_build_probe:
            verify_u2_binding(raw_screen, phone, expected_serial=serial)
        screen = GuardedScreen(raw_screen, verify, dump, allow_writes, inspect, forbid_search=is_feed_only)
        health_guard.attach_screen(raw_screen)
        try:
            setattr(screen, "health_guard", health_guard)
        except Exception:  # noqa: BLE001
            pass

        def recover_vpn():
            verify()
            if vpn_ready(vpn_state(phone, USER)):
                return True
            result.vpn_drops += 1
            events.append({"t": "vpn_dropped", "user": USER})
            return ensure_vpn(phone, raw_screen, None, None, USER, "", events.append,
                              in_run=True, sleep=recovery_sleep)

        spec = build_vtubers_spec(
            app, watch_time_s=max(1, int(min(minutes, 6.0) * 60) - (45 if sample_feed else 20)),
            **({"queries": ["hololive", "vtuber"]} if search_stream else {}),
        )
        spec.search_stream = bool(search_stream)
        spec.account_handle = HANDLES[app]
        spec.job_id = out.name
        spec.must_finish_by = initial_deadline
        spec.niche_searches = 0 if is_feed_only else 1
        if allow_writes and is_build_probe:
            spec.targets["likes"] = 10
            spec.targets["follows"] = 3
            spec.targets["subscribes"] = 3
            spec.engage_after_s = 0.0
        if (spec.brand_id, spec.user) != (BRAND, USER):
            raise SessionCutoff("brand_guard", "invalid probe brand or Android user")
        driver = ProbeDriver(spec, phone, screen, events.append, verify=verify, allow_writes=allow_writes,
                             forbid_search=is_feed_only,
                             search_ledger_path=ledger, wall_clock=now, sleep=guarded_sleep,
                             ensure_vpn=recover_vpn, vpn_check_interval_s=5.0,
                             learned_creators_path=out / "learned_creators.json")
        driver.nsf2_long_session = False
        screen.permit_write = driver.can_write
        worker = RUNNERS[app](driver)
        driver.app_package = worker.package
        with daytime_probe():
            verify()
            worker.poster._open()
            driver.check_environment(screen.elements())
            driver.handle = verify_probe_account(worker, expected_handle=spec.account_handle, expected_user=USER)
            if is_build_probe:
                if (
                    (spec.brand_id, spec.user) != (BRAND, USER)
                    or app not in HANDLES
                    or norm_handle_strict(driver.handle) != HANDLES[app]
                    or getattr(phone, "expected_model", "") != MODEL
                ):
                    raise SessionCutoff("account_guard", "vtubers build probe prerequisites mismatch")
                deadline = verified_deadline
                guard.deadline = deadline
                spec.must_finish_by = deadline
                guard.check("after account verify")
                if minutes > 6.0:
                    wake_screen_stealth(phone, USER, extend_timeout_ms=max(int(minutes * 60000) + 30000,
                                                                           int(previous_timeout)))
                if not is_feed_only:
                    phone._vtubers_build_probe = {
                        "build_probe": True,
                        "brand_id": BRAND,
                        "user": USER,
                        "app": app,
                        "handle": driver.handle,
                    }
                    driver.nsf2_long_session = (deadline - now()).total_seconds() > 360.0
            if is_feed_only:
                sample_probe_feed(
                    worker, result, sample_feed, deadline=deadline, now=now, require_organic_surface=True,
                )
            else:
                feed_reserve_s = (
                    max(80, min(105, sample_feed * 10))
                    if (sample_feed > 5 and minutes >= 8.0)
                    else (65 if sample_feed else 0)
                )
                spec.targets["watch_time_s"] = max(1, int((deadline - now()).total_seconds()) - (feed_reserve_s if sample_feed else 20))
                seed_wall_deadline = max(now(), deadline - timedelta(seconds=feed_reserve_s))
                watch = WatchEvidence(
                    worker,
                    require_playback_proof=is_build_probe,
                    evidence_dir=out if is_build_probe else None,
                )
                seed_start = now()
                spec.must_finish_by = seed_wall_deadline
                try:
                    if spec.search_stream:
                        worker._run_search_stream(deadline=deadline - timedelta(seconds=feed_reserve_s if sample_feed else 5))
                    else:
                        worker._run_seed_phase()
                except SessionCutoff as cutoff:
                    if not (
                        sample_feed
                        and cutoff.reason_code == "window_cutoff"
                        and now() < deadline - timedelta(seconds=8)
                    ):
                        raise
                    driver.end_item()
                    events.append({
                        "t": "seed_phase_cutoff",
                        "reason": "seed_reserve",
                        "remaining_s": round((deadline - now()).total_seconds(), 2),
                    })
                finally:
                    spec.must_finish_by = deadline
                    result.seed_time = max(0.0, (now() - seed_start).total_seconds())
                    try:
                        watch.score(result)
                        if spec.search_stream:
                            result.checkpoints["verified_search_stream_watches"] = len(watch.stream_verified)
                    finally:
                        detach = getattr(watch, "detach", None)
                        if callable(detach):
                            detach()
                sample_probe_feed(
                    worker,
                    result,
                    sample_feed,
                    deadline=deadline,
                    now=now,
                    require_organic_surface=is_build_probe,
                    refresh_feed=True,
                    watch_niche=True,
                )
    except Exception as exc:  # noqa: BLE001 - also catch u2/adbutils/http exceptions so reports still write
        if isinstance(exc, OutsideWindow) and not switched:
            raise
        if not _is_recoverable_infra_exc(exc):
            raise
        reason = getattr(exc, "reason_code", "") or type(exc).__name__
        detail = EMAIL.sub("<email>", str(exc)).strip()
        if detail:
            result.checkpoints["stop_detail"] = detail
        events.append({"t": "probe_stopped", "reason": reason, **({"detail": detail} if detail else {})})
    finally:
        if "health_guard" in locals() and locals().get("health_guard") is not None:
            result.checkpoints["phone_health_summary"] = locals()["health_guard"].summary()
        if phone is not None and hasattr(phone, "health_guard"):
            try:
                setattr(phone, "health_guard", None)
            except Exception:  # noqa: BLE001
                pass
        if phone is not None and hasattr(phone, "_vtubers_build_probe"):
            try:
                delattr(phone, "_vtubers_build_probe")
            except AttributeError:
                pass
        try:
            if locked and phone is not None and worker is not None and switched and hasattr(phone, "force_stop"):
                in_window = True
                try:
                    check_probe_window(now())
                except OutsideWindow:
                    in_window = False
                if in_window:
                    try:
                        with guard.cleanup():
                            if current_user(phone) == USER:
                                phone.force_stop(worker.package, user=USER)
                    except Exception as exc:  # noqa: BLE001 - best effort to prevent PiP leak across runs
                        if isinstance(exc, AdbLinkLostError) and isinstance(phone, _PinnedTransportAdbPhone):
                            pass  # fall through so recover_probe_cleanup() can reconnect and restore User 0
                        elif _is_fatal_stop(exc):
                            raise
            if phone is not None and (switched or zone_changed or screen is not None):
                if isinstance(phone, _PinnedTransportAdbPhone):
                    try:
                        recover_probe_cleanup(
                            phone,
                            screen=screen,
                            switched=switched,
                            previous_timeout=previous_timeout,
                            zone_changed=zone_changed,
                            events=events,
                            lock_held=locked,
                            now=now,
                            clock=getattr(phone, "_clock", time.monotonic),
                            sleep=sleep,
                        )
                    except (OutsideWindow, KeyboardInterrupt):
                        raise
                    except Exception as exc:  # noqa: BLE001 - still write events.json/report.json
                        events.append({"t": "cleanup_error", "action": "cleanup recovery", "error": type(exc).__name__})
                else:
                    cleanup_probe(phone, screen, switched, previous_timeout, zone_changed, events, sleep)
        finally:
            try:
                if phone is not None:
                    closer = getattr(phone, "close", None)
                    if callable(closer):
                        try:
                            closer()
                        except Exception as exc:  # noqa: BLE001 - never block PhoneLock.release() on close errors
                            if _is_fatal_stop(exc):
                                raise
            finally:
                held_fn = getattr(lock, "held_by_me", None)
                if locked or (callable(held_fn) and held_fn()):
                    try:
                        if lock.release() is False:
                            raise RuntimeError("phone lock was not released")
                    except (RuntimeError, OSError) as exc:
                        events.append({"t": "cleanup_error", "action": "release phone lock", "error": type(exc).__name__})

    first_swipes = [ev for ev in events if ev.get("t") == "feed_swipe" and not ev.get("retry")]
    retry_swipes = [ev for ev in events if ev.get("t") == "feed_swipe" and ev.get("retry")]
    result.checkpoints["swipes_total"] = len(first_swipes)
    result.checkpoints["swipes_not_moved"] = sum(not ev.get("moved", True) for ev in first_swipes)
    result.checkpoints["swipes_retry_recovered"] = sum(bool(ev.get("moved")) for ev in retry_swipes)

    cleanup_failed = any(ev["t"] == "cleanup_error" for ev in events)
    observed_metrics = None
    if is_build_probe and ledger_snapshotted and (is_feed_only or watch is None or watch.nsf2_metrics is None):
        observed_metrics, ledger_added, event_searches, ledger_corrupt = _observe_ledger_and_event_searches(
            ledger_path_used, app, ledger_before_keys, ledger_before_total, events,
        )
        if is_feed_only:
            result.checkpoints["feed_only_searches_observed"] = observed_metrics["searches"]
            result.checkpoints["feed_only_ledger_added"] = ledger_added
            result.checkpoints["feed_only_search_events"] = event_searches
            if ledger_corrupt or observed_metrics["searches"] > 0 or ledger_added > 0 or event_searches > 0:
                reason = reason or "search_guard"
                events.append({
                    "t": "probe_stopped",
                    "reason": "search_guard",
                    "observed_searches": observed_metrics["searches"],
                    "ledger_added": ledger_added,
                    "event_searches": event_searches,
                    "ledger_corrupt": ledger_corrupt,
                })
    if is_feed_only:
        result.passed = result.feed_total > 0 and not cleanup_failed and not reason
        seed_ok = False
        result.reason = reason or (
            f"sampled {result.feed_hits}/{result.feed_total} feed items"
            if result.passed
            else "no readable feed items sampled"
        )
    else:
        result.passed = result.passed and not cleanup_failed and not reason
        seed_ok = result.passed
        result.reason = reason or ("three distinct verified seed watches" if result.passed else
                                   "fewer than three distinct verified seed watches")
        if search_stream:
            verified = result.checkpoints.get("verified_search_stream_watches", 0)
            stream_ok = result.search_ok and verified >= 3
            result.passed = (stream_ok or seed_ok) and not cleanup_failed and not reason and not result.wrong_profiles
            result.reason = reason or (
                "three distinct verified niche search-stream watches" if stream_ok else
                "three distinct verified creator fallback watches" if seed_ok else
                f"{verified}/3 distinct verified niche search-stream watches"
            )
    if cleanup_failed:
        result.reason += "; cleanup error"
    if out is None:
        out = _mkdir_with_retry(out_dir / f"{now():%Y%m%d-%H%M%S-%f}-{app}-{label}", sleep=sleep)
    report = {
        "mode": "live", "vtubers_build_probe": is_build_probe,
        "frozen_niche_sha256": digest, "output_dir": str(out),
        "seed_ok": seed_ok, "seed_time": result.seed_time, "seeded_handles": result.seeded_handles,
        "feed_niche": {"hits": result.feed_hits, "total": result.feed_total},
        "niche_watch_share": {"niche_watch_s": result.niche_watch_s, "all_watch_s": result.all_watch_s},
        "vpn_drops": result.vpn_drops,
        "apps": summarize([result], [app]), "cases": [asdict(result)],
    }
    if driver is not None:
        report["watch_stats"] = driver.watch_stats()
        report["writes"] = {
            "total": driver.writes,
            "likes": driver.likes,
            "follows": driver.follows,
            "subscribes": driver.subscribes,
            "saves": driver.saves,
            "comments": driver.comments,
            "refused": dict(driver.writes_refused),
        }
    if is_feed_only:
        report["feed_only"] = True
    if search_stream:
        report["search_stream_ok"] = result.passed and stream_ok
    if is_build_probe:
        nsf2_metrics = (
            watch.nsf2_metrics
            if watch is not None and watch.nsf2_metrics is not None
            else (observed_metrics if observed_metrics is not None else score_session_metrics([]))
        )
        report["nsf2_metrics"] = nsf2_metrics
        evidence_payload = {
            "app": app,
            "vtubers_build_probe": True,
            "feed_only": is_feed_only,
            "metric_events": watch.metric_events if watch is not None else [],
            "evidence": watch.playback_evidence if watch is not None else [],
            "nsf2_metrics": nsf2_metrics,
        }
        _write_text_with_retry(
            out / "playback_evidence.json",
            EMAIL.sub("<email>", json.dumps(evidence_payload, indent=2)),
            sleep=sleep,
        )
    _write_text_with_retry(out / "events.json", EMAIL.sub("<email>", json.dumps(events, indent=2)), sleep=sleep)
    _write_text_with_retry(out / "report.json", json.dumps(report, indent=2), sleep=sleep)
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--app", default="all", help="all, ig, tt, yt, or a comma-separated list")
    parser.add_argument("--s11-dir", type=Path, default=SHARED_DATA / S11_NAME)
    parser.add_argument("--json", action="store_true", help="print the full report as JSON")
    parser.add_argument("--out-dir", type=Path, default=ROOT / "data" / "nichebench", help="live report directory")
    parser.add_argument("--live", choices=tuple(ALIASES), help="run one guarded User 11 probe")
    parser.add_argument("--minutes", type=float, default=4.5, help="live duration, at most 6 minutes")
    parser.add_argument("--sample-feed", type=int, default=20, help="score up to 20 feed items, or 0 to skip")
    parser.add_argument("--label", default="probe", help="letters, digits, hyphen or underscore")
    parser.add_argument("--allow-writes", action="store_true", help="allow the existing plan and write gate")
    parser.add_argument("--search-stream", action="store_true", help="watch videos in keyword search results during a live probe")
    parser.add_argument("--vtubers-build-probe", action="store_true",
                        help="explicit opt-in for vtubers User 11 build probes (>6m duration and repeated logged searches)")
    parser.add_argument("--feed-only", action="store_true",
                        help="search-free live feed sample (requires --live, --vtubers-build-probe, --sample-feed 1..20, no --allow-writes)")
    parser.add_argument("--verified-mdns", action="store_true",
                        help="build-only opt-in allowing an existing paired active Infinix mDNS TLS row after getprop identity check (prefers exact USB)")
    parser.add_argument("--strict", action="store_true", help="exit 1 if any replay or probe fails")
    args = parser.parse_args(argv)
    if args.vtubers_build_probe and not args.live:
        parser.error("--vtubers-build-probe requires --live")
    if args.verified_mdns and (not args.live or not args.vtubers_build_probe):
        parser.error("--verified-mdns requires --live and --vtubers-build-probe")
    if args.feed_only:
        if not args.live or not args.vtubers_build_probe:
            parser.error("--feed-only requires --live and --vtubers-build-probe")
        if args.allow_writes:
            parser.error("--feed-only cannot be combined with --allow-writes")
        if args.search_stream:
            parser.error("--feed-only cannot be combined with --search-stream")
        if not 1 <= args.sample_feed <= 20:
            parser.error("--feed-only requires --sample-feed between 1 and 20")
    if not 0 <= args.sample_feed <= 20:
        parser.error("--sample-feed must be between 0 and 20")
    if not math.isfinite(args.minutes) or args.minutes <= 0 or (not args.vtubers_build_probe and args.minutes > 6):
        parser.error("--minutes must be finite and greater than 0 (at most 6 unless --vtubers-build-probe)")
    if not DUMP_NAME.fullmatch(args.label):
        parser.error("invalid --label")
    try:
        if args.live:
            report = run_live(ALIASES[args.live], minutes=args.minutes, sample_feed=args.sample_feed,
                              label=args.label, out_dir=args.out_dir, allow_writes=args.allow_writes,
                              search_stream=args.search_stream, vtubers_build_probe=args.vtubers_build_probe,
                              feed_only=args.feed_only, verified_mdns=args.verified_mdns)
        else:
            report = run_offline(normalize_apps(args.app), args.s11_dir, args.sample_feed)
    except (ValueError, OSError, OutsideWindow) as exc:
        parser.error(str(exc))
    print(json.dumps(report, indent=2) if args.json else format_report(report))
    return int((args.strict or args.live is not None) and any(not r["passed"] for r in report["cases"]))


if __name__ == "__main__":
    raise SystemExit(main())

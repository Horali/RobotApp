"""Whole-session offline action-driven fake phone replay for NSF2.

Loads ALL captures from the three named sibling paths (RobotApp-niche/data/nichebench,
RobotApp/data/nichebench, RobotApp/data/s11-2026-12-14) plus modeled legacy scenarios,
keeping observed and modeled results strictly separated.

No production code edits, no ADB/phone/network calls, no synthetic successes.
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime, timedelta
from pathlib import Path
from statistics import mean
from tempfile import TemporaryDirectory
from typing import Any
from xml.etree import ElementTree

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
TOOLS_DIR = Path(__file__).resolve().parent
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import nsf2_metrics

from robotapp.errors import NeedsHuman, NonRecoverableStop
from robotapp.ui import Element
from robotapp.warmup import creators
from robotapp.warmup.base import SessionCutoff, WarmupSessionDriver, filter_app_elements
from robotapp.warmup.instagram import reel_authors, reel_metadata
from robotapp.warmup.niche_extract import extract_niche_signals
from robotapp.warmup.nichebench import (
    ALIASES,
    BRAND,
    CASES,
    EMAIL,
    HANDLES,
    PERMANENT_BLOCK,
    PUBLISH_IDS,
    RUNNERS,
    S11_NAME,
    USER,
    WRITE_IDS,
    CapturedScreen,
    CaseResult,
    WatchEvidence,
    captured_seed,
    count_vpn_drops,
    frozen_checksum,
    has_ad,
    load_dump,
    playback_identity,
    probe_account,
    real_feed_text,
    run_captured_feed,
    run_captured_health,
    run_legacy,
    sample_probe_feed,
    seed_failure,
    verify_recorded_account,
)
from robotapp.warmup.plan import stable_target_id
from robotapp.warmup.replay_screen import (
    DEFAULT_ACTIVITIES,
    REPLAY_SCENARIOS,
    ReplayPhone,
    SimClock,
    build_vtubers_spec,
)
from robotapp.warmup.seed_steer import (
    MAX_SEED_PHASE_S,
    is_real_video_player,
    norm_handle_strict,
    pick_seed_targets,
    strip_bidi,
)
from robotapp.warmup.seedbench import normalize_apps
from robotapp.window import WIB

DEFAULT_NICHE_DIR = ROOT.parent / "RobotApp-niche" / "data" / "nichebench"
DEFAULT_MAIN_NICHEBENCH_DIR = ROOT.parent / "RobotApp" / "data" / "nichebench"
DEFAULT_S11_DIR = ROOT.parent / "RobotApp" / "data" / S11_NAME

SCREEN_FILE_RE = re.compile(r"^screen-(\d+)(-ocr)?\.json$")
CAPTURE_DIR_RE = re.compile(r"^\d{8}-\d{6}-\d+-(instagram|tiktok|youtube)-(.+)$")

SEARCH_EDIT_IDS = {
    "action_bar_search_edit_text",
    "search_bar_text",
    "search_edit_text",
    "i3_",
    "i2t",
    "et_search_kw",
}


def unavailable_recorded_summary() -> dict[str, Any]:
    """Return an empty recorded-events summary for cases with no events.json capture."""
    return {
        "available": False,
        "source": "events.json",
        "event_count": 0,
        "searches": 0,
        "search_attempts": 0,
        "step_search_events": 0,
        "search_replies": 0,
        "reported_seed_watches": 0,
        "reported_full": 0,
        "reported_partial": 0,
        "seed_watch_full": 0,
        "seed_watch_partial": 0,
        "reported_watch_s": 0.0,
        "verified_watches": 0,
        "verified_credit": 0,
        "playback_corroborated": False,
    }


def summarize_recorded_events(events: list[dict[str, Any]]) -> dict[str, Any]:
    """Count raw recorded events without confusing them with replayed verification.

    Each search attempt counts once: a ``t=step name=search`` event starts an
    attempt, and its following ``t=search`` reply does not count again. A step
    with no reply still counts, and a reply with no step counts once.
    ``seed_watch`` full/partial counts stay raw event reports and never grant
    verified playback credit.
    """
    if not isinstance(events, list):
        events = []
    searches = 0
    step_searches = 0
    search_replies = 0
    pending_step_searches = 0
    reported_full = 0
    reported_partial = 0
    reported_watch_s = 0.0
    for ev in events:
        if not isinstance(ev, dict):
            continue
        t = ev.get("t")
        if t == "step" and ev.get("name") == "search":
            searches += 1
            step_searches += 1
            pending_step_searches += 1
        elif t == "search":
            search_replies += 1
            if pending_step_searches > 0:
                pending_step_searches -= 1
            else:
                searches += 1
        elif t == "seed_watch":
            if ev.get("full_watch") is True:
                reported_full += 1
            else:
                reported_partial += 1
            watch_s = ev.get("watch_s")
            if isinstance(watch_s, (int, float)) and not isinstance(watch_s, bool):
                reported_watch_s += float(watch_s)
    summary = unavailable_recorded_summary()
    summary.update({
        "available": True,
        "event_count": len(events),
        "searches": searches,
        "search_attempts": searches,
        "step_search_events": step_searches,
        "search_replies": search_replies,
        "reported_seed_watches": reported_full + reported_partial,
        "reported_full": reported_full,
        "reported_partial": reported_partial,
        "seed_watch_full": reported_full,
        "seed_watch_partial": reported_partial,
        "reported_watch_s": round(reported_watch_s, 3),
    })
    return summary


def _s11_modeled_prefix_steps(checkpoints: dict[str, Any]) -> list[str]:
    """Return ordered unique modeled/synthetic steps used in an S11 replay."""
    steps: list[str] = []
    seen: set[str] = set()
    if checkpoints.get("modeled_search_to_profile"):
        steps.append("modeled_search_to_profile")
        seen.add("modeled_search_to_profile")
    if "modeled_you_recovered" in checkpoints:
        steps.append("modeled_you_recovered")
        seen.add("modeled_you_recovered")
    route = checkpoints.get("frame_route")
    if isinstance(route, list):
        for step in route:
            if isinstance(step, str) and (step.startswith("modeled:") or step == "cold-start"):
                if step not in seen:
                    steps.append(step)
                    seen.add(step)
    return steps


def _s11_has_modeled_prefix(checkpoints: dict[str, Any]) -> bool:
    """Return True when an S11 replay used a modeled prefix or synthetic frame."""
    return bool(_s11_modeled_prefix_steps(checkpoints))


def _rid_suffix(el: Element) -> str:
    return el.resource_id.rsplit("/", 1)[-1] if el.resource_id else ""


def _app_elements(elements: list[Element]) -> list[Element]:
    return [e for e in elements if not e.resource_id.startswith("com.android.systemui:")]


def _selected_labels(elements: list[Element]) -> set[str]:
    out: set[str] = set()
    for e in elements:
        if e.selected:
            for val in (e.text, e.desc):
                if val and val.strip():
                    out.add(val.strip().casefold())
    return out


def _all_labels(elements: list[Element]) -> set[str]:
    out: set[str] = set()
    for e in elements:
        for val in (e.text, e.desc):
            if val and val.strip():
                out.add(val.strip().casefold())
    return out


def _frame_signature(app: str, elements: list[Element]) -> tuple[Any, ...]:
    app_els = _app_elements(elements)
    texts = tuple(
        (e.text or e.desc).strip()[:48]
        for e in app_els
        if (e.text or e.desc).strip()
    )[:14]
    sel = tuple(sorted(_selected_labels(app_els)))[:6]
    return (len(app_els), sel, texts)


_YT_HANDLE_TOKEN = re.compile(r"(?:^|\s)(@[A-Za-z0-9._-]+)")
_YT_PLAY_SUFFIX = re.compile(r"\s+-\s+play\s+(?:video|short)\b.*$", re.IGNORECASE)
_YT_GO_TO_CHANNEL = re.compile(r"go to channel\s+(.+)$", re.IGNORECASE)
_YT_SUBSCRIBE_TO = re.compile(r"^subscribe to\s+(.+)$", re.IGNORECASE)
_YT_GENERIC_TITLES = {
    "navigate up", "search", "show more", "home", "videos", "shorts", "posts", "live", "playlists",
    "latest", "popular", "oldest", "subscribe", "subscribed", "create", "you", "more options",
}


def _name_key(text: str) -> str:
    """Normalize a display name or handle so a result row and a profile title compare equal."""
    return " ".join(strip_bidi(text or "").split()).casefold().lstrip("@").rstrip(". ")


def _yt_channel_name(el: Element) -> str:
    """Return the channel name a YouTube element states, or "" when it names none."""
    for raw in (el.desc, el.text):
        value = " ".join(strip_bidi(raw or "").split())
        if not value:
            continue
        value = _YT_PLAY_SUFFIX.sub("", value)
        m = _YT_SUBSCRIBE_TO.match(value)
        if m:
            return m.group(1).strip()
        m = _YT_GO_TO_CHANNEL.search(value)
        if m:
            name = m.group(1).lstrip(" -").strip()
            if name and name.casefold() not in {"play video", "play short"}:
                return name
    return ""


def _extract_player_key(app: str, elements: list[Element]) -> tuple[str, str, str, str] | None:
    """Return a deduplication key for a real video player frame, or None."""
    app_els = _app_elements(elements)
    if has_ad(app_els):
        return None
    is_short = is_real_video_player(app, app_els, long_form=False)
    is_long = is_real_video_player(app, app_els, long_form=True)
    if not (is_short or is_long):
        return None
    if app == "instagram":
        author, caption = reel_metadata(app_els)
        post_time, music = "", ""
    elif app == "tiktok":
        author = next((e.text for e in app_els if _rid_suffix(e) == "title" and e.text), "")
        caption = next((e.text for e in app_els if _rid_suffix(e) == "desc" and e.text), "")
        post_time = next((strip_bidi(e.text).casefold() for e in app_els if _rid_suffix(e) == "tv_post_time" and e.text), "")
        music = next((strip_bidi(e.text).casefold() for e in app_els if _rid_suffix(e) == "ptm" and e.text), "")
    else:
        # YouTube Shorts or long-form player
        author = next((e.text or e.desc for e in app_els if _rid_suffix(e) in {"reel_channel_title", "channel_name", "owner_text"} and (e.text or e.desc)), "")
        caption = next((e.text or e.desc for e in app_els if _rid_suffix(e) in {"reel_player_title", "title", "video_title"} and (e.text or e.desc)), "")
        if not author:
            author = next((e.desc for e in app_els if e.desc.startswith("Go to channel ")), "")
        if not author:
            author = next(
                (m.group(1) for e in app_els for m in (_YT_HANDLE_TOKEN.search(e.text or e.desc or ""),) if m),
                "",
            )
        if not caption:
            # Shorts players without caption resource ids: the title sits in the lower-left text block.
            height = max((e.bounds[3] for e in app_els if not e.resource_id.startswith("com.android")), default=0) or 1
            author_key = norm_handle_strict(author)
            caption = next(
                (
                    e.text.strip()
                    for e in app_els
                    if e.text.strip()
                    and norm_handle_strict(e.text) != author_key
                    and e.bounds[1] >= height * 0.55
                    and e.bounds[3] <= height * 0.92
                    and e.bounds[0] < 1080 * 0.78
                ),
                "",
            )
        post_time, music = "", ""
    norm_a = norm_handle_strict(author)
    norm_c = " ".join((caption or "").casefold().split())
    if not norm_a and not norm_c:
        return None
    return (norm_a, norm_c[:80], post_time, music)


@dataclass
class FrameEntry:
    name: str
    index: int
    elements: list[Element]
    ocr_elements: list[Element] | None = None


@dataclass
class CapturedSessionIndex:
    """Indexed surfaces and metadata extracted from one live probe capture directory."""

    folder: Path
    source: str
    app: str
    label: str
    case_name: str
    recorded_kind: str = "seed"
    frames_total: int = 0
    invalid_dumps: list[str] = field(default_factory=list)
    missing_evidence: list[str] = field(default_factory=list)
    recorded_queries: list[str] = field(default_factory=list)
    recorded_profiles: list[dict[str, Any]] = field(default_factory=list)
    recorded_stop_reason: str = ""
    recorded_vpn_drops: int = 0
    recorded_seed_phase_s: float | None = None
    recorded_watch_s: float = 0.0
    recorded: dict[str, Any] = field(default_factory=unavailable_recorded_summary)
    per_read_s: float = 0.0
    surfaces: dict[str, list[FrameEntry]] = field(default_factory=dict)
    surface_ocr: dict[str, list[Element]] = field(default_factory=dict)
    seed_playback: list[FrameEntry] = field(default_factory=list)
    feed_sample: list[FrameEntry] = field(default_factory=list)
    screen_size: tuple[int, int] = (1080, 2460)
    all_frames: list[FrameEntry] = field(default_factory=list)


def _yt_sheet_type(app_els: list[Element]) -> str:
    """Return the casefolded value of the YouTube search-filter "Type" dropdown, or ""."""
    label = next((e for e in app_els if _rid_suffix(e) == "label" and e.says("Type")), None)
    if label is None:
        label = next((e for e in app_els if e.says("Type") and e.bounds[0] < 400), None)
    if label is None:
        return ""
    best: tuple[int, Element] | None = None
    for e in app_els:
        if _rid_suffix(e) != "spinner_dropdown_item" or not (e.text or e.desc).strip():
            continue
        overlap = min(e.bounds[3], label.bounds[3]) - max(e.bounds[1], label.bounds[1])
        if overlap > 0 and (best is None or overlap > best[0]):
            best = (overlap, e)
    return (best[1].text or best[1].desc).strip().casefold() if best else ""


def _yt_bottom_shorts_selected(app_els: list[Element], height: int) -> bool:
    return any(
        e.selected and e.says("Shorts") and e.center[1] > height * 0.84
        for e in app_els
    )


def _yt_feed_shell(app_els: list[Element], width: int, height: int) -> bool:
    """True when the Shorts tab header (Search and More actions) is on screen: the organic feed shell."""
    for e in app_els:
        if e.center[1] >= height * 0.12:
            continue
        if e.says("More actions"):
            return True
        if e.says("Search") and e.center[0] > width * 0.6:
            return True
    return False


def _classify_frame(
    app: str,
    elements: list[Element],
    own_handle: str,
    *,
    seen_search: bool,
    seen_seed_done: bool,
    picker_seen: bool = False,
    width: int = 1080,
    height: int = 2460,
) -> str:
    app_els = _app_elements(elements)
    if not app_els:
        return "empty"
    rids = {_rid_suffix(e) for e in app_els if e.resource_id}
    sel = _selected_labels(app_els)
    labels = _all_labels(app_els)
    has_edit = bool(rids & SEARCH_EDIT_IDS)
    is_player_short = is_real_video_player(app, app_els, long_form=False)
    is_player_long = is_real_video_player(app, app_els, long_form=True)

    if app == "instagram":
        ab_title = norm_handle_strict(
            next((e.text for e in app_els if _rid_suffix(e) == "action_bar_title" and e.text), "")
        )
        if "profile" in sel or (ab_title and ab_title == own_handle):
            return "own_profile"
        if "search and explore" in sel:
            return "explore"
        if has_edit:
            if "accounts" in sel:
                return "results_accounts"
            if "for you" in sel or "top" in sel or "reels" in sel:
                return "results_top"
            return "search_input"
        if is_player_short:
            if "reels" in sel:
                return "feed_sample" if seen_search else "home"
            return "seed_playback"
        if ab_title and ab_title != own_handle:
            if "reels" in sel:
                return "creator_reels"
            return "creator_profile"
        if "home" in sel:
            return "home"
        if "reels" in sel:
            return "feed_sample" if seen_search else "home"
        return "other"

    if app == "tiktok":
        if "profile" in sel:
            return "own_profile"
        if has_edit:
            if "users" in sel:
                return "results_users"
            if "top" in sel or "videos" in sel:
                return "results_top"
            return "search_input"
        if is_player_short:
            if "for you" in sel or "home" in sel:
                return "feed_sample" if seen_search else "home"
            return "seed_playback"
        if ("videos" in sel or "posts" in sel) and "profile" not in sel:
            return "creator_profile"
        if "for you" in sel or "home" in sel:
            return "feed_sample" if seen_search else "home"
        return "other"

    # YouTube
    if "you" in sel:
        if any(e.says("View channel") for e in app_els):
            return "own_profile"
        return "own_channel"
    if has_edit and "more options" not in labels:
        return "search_input"
    if "search filters" in labels and "help & feedback" in labels:
        return "yt_filter_menu"
    if "search filters" in labels and "type" in labels:
        sheet_el = next(
            (
                e for e in app_els
                if _rid_suffix(e) == "spinner_dropdown_item" and e.selected and (e.text or e.desc).strip()
            ),
            None,
        )
        sheet_type = _yt_sheet_type(app_els)
        if sheet_type and sheet_type != "all" and (sheet_el is not None or picker_seen):
            return "yt_filter_sheet_selected"
        return "yt_filter_sheet"
    if {"all", "videos"} <= labels and "search filters" not in labels and len(app_els) <= 35:
        return "yt_filter_type_picker"
    if _yt_bottom_shorts_selected(app_els, height):
        # Only the bottom-bar Shorts tab means the organic feed. A real player without the
        # Shorts header (Search / More actions) was opened from results or a creator: seed.
        if (is_player_short or is_player_long) and not _yt_feed_shell(app_els, width, height):
            return "seed_playback"
        return "feed_sample" if seen_search else "home"
    if is_player_short or is_player_long:
        return "seed_playback"
    if "more options" in labels and any(e.says("Navigate up") for e in app_els):
        if seen_seed_done:
            return "results_filtered"
        return "results_top"
    if ("videos" in sel or "shorts" in sel) and "home" in sel:
        if "videos" in sel:
            return "creator_videos"
        return "creator_shorts"
    if any(
        _rid_suffix(e) in {"channel_handle", "subscribe_button"} or e.says("Subscribe")
        for e in app_els
    ) and "home" in sel:
        return "creator_profile"
    if "home" in sel:
        return "home"
    return "other"


def index_probe_capture(folder: Path, source: str) -> CapturedSessionIndex:
    """Parse one live-probe capture directory into strict state buckets without inventing frames."""
    m = CAPTURE_DIR_RE.match(folder.name)
    app = m.group(1) if m else ""
    label = m.group(2) if m else folder.name
    report_data: dict[str, Any] = {}
    events_data: list[dict[str, Any]] = []
    missing: list[str] = []

    report_path = folder / "report.json"
    if report_path.is_file():
        try:
            report_data = json.loads(report_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            missing.append("report.json:unreadable")
    else:
        missing.append("report.json")

    events_path = folder / "events.json"
    events_ok = False
    if events_path.is_file():
        try:
            raw_ev = json.loads(events_path.read_text(encoding="utf-8"))
            if isinstance(raw_ev, list):
                events_data = raw_ev
                events_ok = True
            else:
                missing.append("events.json:not_a_list")
        except (OSError, ValueError):
            missing.append("events.json:unreadable")
    else:
        missing.append("events.json")

    if not app and report_data.get("cases"):
        app = str(report_data["cases"][0].get("app") or "")
    if not app:
        app = "unknown"

    recorded_kind = "seed"
    if report_data.get("cases"):
        recorded_kind = str(report_data["cases"][0].get("kind") or "seed")

    idx = CapturedSessionIndex(
        folder=folder,
        source=source,
        app=app,
        label=label,
        case_name=f"{source}_{app}_{label}",
        recorded_kind=recorded_kind,
        recorded=summarize_recorded_events(events_data) if events_ok else unavailable_recorded_summary(),
        missing_evidence=missing,
    )

    for ev in events_data:
        t = ev.get("t")
        if t == "search" and ev.get("query"):
            idx.recorded_queries.append(str(ev["query"]))
        elif t == "seed_profile":
            idx.recorded_profiles.append(ev)
        elif t == "probe_stopped" and ev.get("reason"):
            idx.recorded_stop_reason = str(ev["reason"])
        elif t == "vpn_dropped":
            idx.recorded_vpn_drops += 1
        elif t == "seed_phase_done" and isinstance(ev.get("seed_phase_s"), (int, float)):
            idx.recorded_seed_phase_s = float(ev["seed_phase_s"])
        elif t in ("seed_watch", "search_stream_item") and isinstance(ev.get("watch_s"), (int, float)):
            idx.recorded_watch_s += float(ev["watch_s"])

    if idx.recorded_seed_phase_s is None and isinstance(report_data.get("seed_time"), (int, float)):
        idx.recorded_seed_phase_s = float(report_data["seed_time"])
    if isinstance(report_data.get("vpn_drops"), int):
        idx.recorded_vpn_drops = max(idx.recorded_vpn_drops, report_data["vpn_drops"])

    # Load all screen-*.json files, pairing -ocr with their base frame index.
    base_screens: dict[int, tuple[str, list[Element]]] = {}
    ocr_screens: dict[int, list[Element]] = {}
    max_x, max_y = 1080, 2460
    for path in sorted(folder.glob("screen-*.json")):
        sm = SCREEN_FILE_RE.match(path.name)
        if not sm:
            continue
        num = int(sm.group(1))
        is_ocr = bool(sm.group(2))
        try:
            els = load_dump(path)
        except (ValueError, TypeError, OSError) as exc:
            idx.invalid_dumps.append(f"{path.name}: {type(exc).__name__}")
            continue
        if els is None:
            idx.invalid_dumps.append(f"{path.name}: empty_or_non_ui")
            continue
        for e in els:
            if e.bounds[2] > max_x:
                max_x = e.bounds[2]
            if e.bounds[3] > max_y:
                max_y = e.bounds[3]
        if is_ocr:
            ocr_screens[num] = els
        else:
            base_screens[num] = (path.stem, els)

    idx.screen_size = (max_x, max_y)
    own_handle = HANDLES.get(app, "")
    seen_search = False
    seen_filter = False
    picker_seen = False
    seen_playback_keys: set[tuple[str, str, str, str]] = set()
    last_sig_by_surface: dict[str, tuple[Any, ...]] = {}
    pre_feed_count = 0

    all_nums = sorted(set(base_screens) | set(ocr_screens))
    for num in all_nums:
        is_ocr_only = num not in base_screens
        if is_ocr_only:
            name = f"screen-{num:04d}-ocr"
            els = ocr_screens[num]
            ocr_els = els
        else:
            name, els = base_screens[num]
            ocr_els = ocr_screens.get(num) or ocr_screens.get(num + 1)
        entry = FrameEntry(name=name, index=num, elements=els, ocr_elements=ocr_els)
        idx.all_frames.append(entry)
        surface = _classify_frame(
            app, els, own_handle,
            seen_search=seen_search, seen_seed_done=seen_filter,
            picker_seen=picker_seen, width=1080, height=max_y,
        )

        if is_ocr_only:
            idx.surface_ocr[surface] = els
            continue

        if surface == "yt_filter_type_picker":
            picker_seen = True
        elif surface in {"results_filtered", "results_top", "home", "feed_sample", "seed_playback"}:
            picker_seen = False

        if surface in {"search_input", "results_top", "results_accounts", "results_users", "results_filtered"}:
            seen_search = True
        if surface in {"yt_filter_menu", "yt_filter_sheet", "yt_filter_type_picker", "yt_filter_sheet_selected"}:
            seen_filter = True

        if surface == "seed_playback":
            key = _extract_player_key(app, els)
            if key is not None and key not in seen_playback_keys:
                seen_playback_keys.add(key)
                idx.seed_playback.append(entry)
            pre_feed_count += 1
        elif surface == "feed_sample":
            sig = _frame_signature(app, els)
            if last_sig_by_surface.get("feed_sample") != sig:
                idx.feed_sample.append(entry)
                last_sig_by_surface["feed_sample"] = sig
        else:
            sig = _frame_signature(app, els)
            if last_sig_by_surface.get(surface) != sig:
                idx.surfaces.setdefault(surface, []).append(entry)
                last_sig_by_surface[surface] = sig
            if not idx.feed_sample:
                pre_feed_count += 1

    # On YouTube, a blank loading You-tab frame (no channel text) can precede the loaded own_channel frame.
    if app == "youtube" and "own_channel" in idx.surfaces and len(idx.surfaces["own_channel"]) > 1:
        idx.surfaces["own_channel"].sort(
            key=lambda fe: not any(
                (e.text or e.desc).strip().casefold().find("vtubers") >= 0
                or "@" in (e.text or e.desc)
                for e in fe.elements
            )
        )

    idx.frames_total = len(idx.all_frames)
    if idx.frames_total == 0:
        idx.missing_evidence.append("no_saved_ui_frames")

    # Derive realistic per-screen-read clock overhead from observed live timing so
    # budget-cut failures (e.g. r5_tt hitting MAX_SEED_PHASE_S) reproduce honestly.
    if idx.recorded_seed_phase_s is not None and pre_feed_count > 0:
        nav_s = max(0.0, idx.recorded_seed_phase_s - idx.recorded_watch_s)
        idx.per_read_s = min(4.0, round(nav_s / max(1, pre_feed_count), 3))

    return idx


@dataclass(frozen=True)
class CreatorIdentity:
    """Handles and display names a search row or a creator frame states about one creator."""

    handles: frozenset[str] = frozenset()
    names: frozenset[str] = frozenset()

    def matches_row(self, app: str, other: "CreatorIdentity") -> bool:
        """Instagram and TikTok rows match on the exact handle only; YouTube also on the channel name."""
        if self.handles & other.handles:
            return True
        return app == "youtube" and bool(self.names & other.names)

    def owns_author(self, author_key: str) -> bool:
        key = norm_handle_strict(author_key)
        return bool(key) and (key in self.handles or _name_key(key) in self.names)


CREATOR_STATES = ("creator_profile", "creator_reels", "creator_videos", "creator_shorts")
IG_ROW_RIDS = {
    "row_search_user_username", "row_search_user_container", "row_search_user_fullname",
    "row_search_user_info_container",
}
TT_ROW_RIDS = {"tv_username", "tv_aweme_id", "tv_desc", "vku", "lyx"}
IG_TILE_RIDS = {"image_button", "preview_clip_thumbnail", "media_set_row_content_identifier"}


def _profile_identity(app: str, elements: list[Element], height: int) -> CreatorIdentity | None:
    """Read whose profile a creator frame shows. Return None when the frame names nobody."""
    app_els = _app_elements(elements)
    handles: set[str] = set()
    names: set[str] = set()
    if app == "instagram":
        title = next((e.text for e in app_els if _rid_suffix(e) == "action_bar_title" and e.text), "")
        if norm_handle_strict(title):
            handles.add(norm_handle_strict(title))
        for e in app_els:
            if _rid_suffix(e) == "profile_header_full_name_above_vanity" and e.text.strip():
                names.add(_name_key(e.text))
    elif app == "tiktok":
        at_el = next(
            (e for e in app_els if _rid_suffix(e) == "ta5" and strip_bidi(e.text).startswith("@")),
            None,
        ) or next(
            (e for e in app_els if e.bounds[1] < height * 0.40 and strip_bidi(e.text or e.desc).startswith("@")),
            None,
        )
        if at_el is not None:
            handle = norm_handle_strict(at_el.text or at_el.desc)
            if handle:
                handles.add(handle)
            above = [
                e for e in app_els
                if e.text.strip() and e is not at_el and e.bounds[3] <= at_el.bounds[1]
                and e.bounds[1] > height * 0.08 and not strip_bidi(e.text).startswith("@")
            ]
            if above:
                names.add(_name_key(max(above, key=lambda e: e.bounds[3]).text))
        for e in app_els:
            if _rid_suffix(e) == "auc" and e.text.strip():
                names.add(_name_key(e.text))
    else:
        for e in app_els:
            full = strip_bidi(e.desc or e.text)
            if full.startswith("@") and " " not in full and len(full) > 1:
                handles.add(norm_handle_strict(full))
            if _YT_SUBSCRIBE_TO.match(" ".join(full.split())):
                name = _yt_channel_name(e)
                if name.startswith("@"):
                    handles.add(norm_handle_strict(name))
                elif name:
                    names.add(_name_key(name))
            elif (
                not e.clickable and height * 0.04 <= e.bounds[1] <= height * 0.32 and full
                and not full.startswith("@") and full.casefold() not in _YT_GENERIC_TITLES
                and "subscriber" not in full.casefold()
            ):
                names.add(_name_key(full))
    if not handles and not names:
        return None
    return CreatorIdentity(frozenset(handles), frozenset(names))


def _row_identity(
    app: str, elements: list[Element], tapped: Element, height: int,
) -> tuple[CreatorIdentity | None, str]:
    """Read which creator the tapped element belongs to. Return (identity, "") or (None, reason)."""
    app_els = _app_elements(elements)
    if app == "youtube":
        direct = _yt_channel_name(tapped)
        found: set[str] = {direct} if direct else set()
        if not found:
            tx1, ty1, tx2, ty2 = tapped.bounds
            inside = {
                n for e in app_els for n in (_yt_channel_name(e),) if n
                and tx1 <= e.center[0] < tx2 and ty1 <= e.center[1] < ty2
            }
            found = inside or {
                n for e in app_els for n in (_yt_channel_name(e),) if n
                and min(e.bounds[3], ty2 + 80) - max(e.bounds[1], ty1 - 40) > 0
            }
        if not found:
            return None, "unreadable"
        if len({_name_key(n) for n in found}) > 1:
            return None, "ambiguous"
        name = next(iter(found))
        if name.startswith("@"):
            return CreatorIdentity(frozenset({norm_handle_strict(name)}), frozenset()), ""
        return CreatorIdentity(frozenset(), frozenset({_name_key(name)})), ""

    anchor_rid = "row_search_user_username" if app == "instagram" else "tv_username"
    extra_rid = "row_search_user_fullname" if app == "instagram" else "tv_aweme_id"
    anchors = sorted(
        (e for e in app_els if _rid_suffix(e) == anchor_rid and norm_handle_strict(e.text)),
        key=lambda e: e.bounds[1],
    )
    if not anchors:
        return None, "unreadable"
    chosen: Element | None = None
    if _rid_suffix(tapped) == anchor_rid and norm_handle_strict(tapped.text):
        chosen = tapped
    else:
        tx1, ty1, tx2, ty2 = tapped.bounds
        inside = [a for a in anchors if tx1 <= a.center[0] < tx2 and ty1 <= a.center[1] < ty2]
        if len(inside) > 1:
            return None, "ambiguous"
        if inside:
            chosen = inside[0]
        else:
            cy = tapped.center[1]
            for i, anchor in enumerate(anchors):
                nxt = anchors[i + 1].bounds[1] if i + 1 < len(anchors) else 10**9
                if anchor.bounds[1] <= cy < nxt:
                    chosen = anchor
    if chosen is None:
        return None, "unreadable"
    position = next(i for i, a in enumerate(anchors) if a is chosen or a.bounds == chosen.bounds)
    band_end = anchors[position + 1].bounds[1] if position + 1 < len(anchors) else 10**9
    names = {
        _name_key(e.text)
        for e in app_els
        if _rid_suffix(e) == extra_rid and e.text.strip() and chosen.bounds[1] <= e.center[1] < band_end
    }
    return CreatorIdentity(frozenset({norm_handle_strict(chosen.text)}), frozenset(names)), ""


def _is_profile_tile(app: str, el: Element, width: int, height: int) -> bool:
    """True for a real video tile of a creator grid (never a generic clickable at some y)."""
    desc = (el.desc or "").casefold()
    if app == "instagram":
        return desc.startswith(("reel by", "video by")) or _rid_suffix(el) in IG_TILE_RIDS
    if app == "tiktok":
        return bool(
            el.enabled and el.clickable and el.bounds[1] > height * 0.16
            and el.area >= width * height * 0.03
            and (_rid_suffix(el) in {"f_g", "cover"} or desc.startswith("video"))
        )
    return bool(el.clickable and el.area >= width * height * 0.03 and re.search(r"play (?:video|short)", desc))


class CaptureSessionPhone(ReplayPhone):
    """Offline fake phone that routes search submit keyevent to CaptureSessionScreen."""

    def __init__(self, app: str, clock: SimClock) -> None:
        super().__init__(app, clock)
        self.screen_ref: CaptureSessionScreen | None = None

    def shell(self, cmd: str, *, timeout: float = 15.0) -> str:
        if "keyevent 66" in cmd and self.screen_ref is not None:
            self.screen_ref.on_submit()
            return ""
        return super().shell(cmd, timeout=timeout)


class CaptureSessionScreen:
    """Action-driven fake phone screen backed strictly by one capture's saved UI frames.

    Never fabricates screens, never skips missing surfaces, never invents playback.
    """

    def __init__(self, session: CapturedSessionIndex, clock: SimClock, *, allow_writes: bool = False) -> None:
        self.session = session
        self.app = session.app
        self.clock = clock
        self.allow_writes = allow_writes
        self.state = self._initial_state()
        self.page_idx = 0
        self.nav_stack: list[tuple[str, int]] = []
        self.typed_query = ""
        self.submitted_queries: list[str] = []
        self.seed_playback_idx = -1
        self.feed_idx = 0
        self.in_feed_phase = False
        self.current: list[Element] = []
        self.last_frame_name: str = ""
        self.actions: list[dict[str, Any]] = []
        self.transitions: list[dict[str, Any]] = []
        self.frame_reads: dict[str, int] = {}
        self.missing_transitions: list[str] = []
        self.forbidden_attempts: list[str] = []
        self._size = session.screen_size
        self.creator: CreatorIdentity | None = None
        self.picked_filter_type = ""
        self.feed_nav_failed = False
        self._seed_author_keys: dict[str, str] = {}

    def _initial_state(self) -> str:
        if "home" in self.session.surfaces:
            return "home"
        if self.session.all_frames:
            first = self.session.all_frames[0]
            for name, frames in self.session.surfaces.items():
                if frames and frames[0].index == first.index:
                    return name
        return "empty"

    def size(self) -> tuple[int, int]:
        return self._size

    def current_fore_app(self) -> tuple[str, str]:
        return DEFAULT_ACTIVITIES.get(self.app, ("", ""))

    def _frames_for(self, state: str) -> list[FrameEntry]:
        """Return the captured frames of a surface, only those of the active creator once one is open."""
        frames = self.session.surfaces.get(state, [])
        if state in CREATOR_STATES and self.creator is not None:
            height = self._size[1]
            frames = [
                f for f in frames
                if (pid := _profile_identity(self.app, f.elements, height)) is None
                or self.creator.matches_row(self.app, pid)
            ]
        return frames

    def _current_entry(self) -> FrameEntry | None:
        if self.state == "seed_playback":
            if 0 <= self.seed_playback_idx < len(self.session.seed_playback):
                return self.session.seed_playback[self.seed_playback_idx]
            return None
        if self.state == "feed_sample":
            if 0 <= self.feed_idx < len(self.session.feed_sample):
                return self.session.feed_sample[self.feed_idx]
            return None
        frames = self._frames_for(self.state)
        if not frames:
            return None
        clamped = min(max(0, self.page_idx), len(frames) - 1)
        return frames[clamped]

    def _note_missing(self, text: str, *, once: bool = False) -> None:
        if once and text in self.missing_transitions:
            return
        self.missing_transitions.append(text)

    def elements(self, *, force_ocr: bool = False) -> list[Element]:
        if self.session.per_read_s > 0.0:
            self.clock.sleep(self.session.per_read_s)
        entry = self._current_entry()
        if entry is None:
            self.current = []
            self.last_frame_name = ""
            return []
        self.last_frame_name = entry.name
        if self.in_feed_phase and self.feed_nav_failed and self.state == "seed_playback":
            # The feed tab never opened: this is seed playback, never an organic feed position.
            self._note_missing("feed_phase:seed_playback_withheld_from_feed_sample", once=True)
            self.current = []
            return []
        self.frame_reads[entry.name] = self.frame_reads.get(entry.name, 0) + 1
        els = list(entry.elements)
        if force_ocr:
            ocr_extra = entry.ocr_elements or self.session.surface_ocr.get(self.state)
            if ocr_extra:
                els.extend(ocr_extra)
        self.current = els
        return list(els)

    def dump_xml(self) -> str:
        # Minimal valid XML for callers that inspect focus on search inputs.
        nodes = []
        for el in self.current:
            rid = el.resource_id.replace('"', "&quot;")
            txt = el.text.replace('"', "&quot;")
            desc = el.desc.replace('"', "&quot;")
            focused = "true" if _rid_suffix(el) in SEARCH_EDIT_IDS and self.state == "search_input" else "false"
            b = f"[{el.bounds[0]},{el.bounds[1]}][{el.bounds[2]},{el.bounds[3]}]"
            nodes.append(
                f'<node text="{txt}" content-desc="{desc}" resource-id="{rid}" '
                f'bounds="{b}" enabled="{str(el.enabled).lower()}" '
                f'clickable="{str(el.clickable).lower()}" selected="{str(el.selected).lower()}" '
                f'focused="{focused}" />'
            )
        return "<hierarchy>" + "".join(nodes) + "</hierarchy>"

    def _has_state(self, target: str) -> bool:
        if target == "seed_playback":
            return bool(self.session.seed_playback)
        if target == "feed_sample":
            return bool(self.session.feed_sample)
        return bool(self._frames_for(target))

    def _transition(self, target: str, *, push: bool = True, reason: str = "") -> bool:
        if not self._has_state(target):
            self.missing_transitions.append(f"{self.state}->{target}({reason})")
            self.transitions.append({
                "from": self.state, "to": target, "ok": False, "reason": f"missing_capture:{reason}",
            })
            return False
        if push and self.state != target:
            self.nav_stack.append((self.state, self.page_idx))
        prev = self.state
        self.state = target
        self.page_idx = 0
        self.transitions.append({"from": prev, "to": target, "ok": True, "reason": reason})
        return True

    def _check_forbidden(self, el: Element) -> bool:
        labels = [v.strip() for v in (el.text, el.desc) if v and v.strip()]
        control = _rid_suffix(el)
        if (
            el.resource_id.startswith("com.android.systemui:")
            or control in PUBLISH_IDS
            or any(PERMANENT_BLOCK.match(label) for label in labels)
        ):
            self.forbidden_attempts.append(f"permanent:{control or labels[:1]}")
            return True
        if not self.allow_writes and control in WRITE_IDS:
            self.forbidden_attempts.append(f"write:{control}")
            return True
        return False

    def _audit(self, method: str, label: str = "", point: tuple[int, int] | None = None) -> None:
        self.actions.append({
            "method": method,
            "state": self.state,
            "frame": self.last_frame_name,
            "label": EMAIL.sub("<email>", label)[:80],
            "point": list(point) if point else None,
        })

    def _visible_elements(self) -> list[Element]:
        entry = self._current_entry()
        if self.current:
            return list(self.current)
        return list(entry.elements) if entry is not None else []

    def _type_spinner(self, el: Element) -> bool:
        """True when the element is the Type dropdown of the YouTube filter sheet."""
        if _rid_suffix(el) != "spinner_dropdown_item":
            return False
        label = next(
            (e for e in self._visible_elements() if _rid_suffix(e) == "label" and e.says("Type")),
            None,
        )
        return bool(label is not None and min(el.bounds[3], label.bounds[3]) - max(el.bounds[1], label.bounds[1]) > 0)

    @staticmethod
    def _query_key(query: str) -> str:
        """Normalize a search query for capture matching (case and whitespace collapse only)."""
        return "".join((query or "").split()).casefold()

    def _allowed_queries(self) -> set[str]:
        """Return the normalized queries this capture really searched.

        Recorded events win. Without events, the query shown in the captured results frames counts.
        """
        recorded = {self._query_key(q) for q in self.session.recorded_queries if q.strip()}
        if recorded:
            return recorded
        placeholders = {
            "search", "search with meta ai", "search youtube", "search tiktok", "search instagram",
            "ask meta ai or search",
        }
        found: set[str] = set()
        for name in ("results_top", "results_accounts", "results_users", "results_filtered"):
            for frame in self.session.surfaces.get(name, []):
                for e in _app_elements(frame.elements):
                    if _rid_suffix(e) in SEARCH_EDIT_IDS | {"search_query"}:
                        text = (e.text or "").strip().casefold()
                        if text and text not in placeholders:
                            found.add(self._query_key(text))
        return found

    def _submit_query(self, query: str) -> None:
        query = query.strip()
        if not query:
            self.missing_transitions.append("submit_empty_query")
            return
        if self.state != "search_input":
            self._note_missing(f"submit_outside_search_input:{self.state}")
            self.transitions.append({
                "from": self.state, "to": "results_top", "ok": False,
                "reason": "missing_capture:submit_outside_search_input",
            })
            return
        if self._query_key(query) not in self._allowed_queries():
            self._note_missing(f"search_input->results_top(submit_unrecorded_query:{query[:40]})")
            self.transitions.append({
                "from": self.state, "to": "results_top", "ok": False,
                "reason": "missing_capture:submit_unrecorded_query",
            })
            return
        if self._transition("results_top", push=True, reason=f"submit:{query}"):
            self.submitted_queries.append(query)

    def _open_creator_from_row(self, el: Element) -> None:
        """Open the captured creator profile only when the tapped row names that exact creator."""
        label = (el.text or el.desc or "").strip()
        height = self._size[1]
        ident, why = _row_identity(self.app, self._visible_elements(), el, height)
        if ident is None:
            self._note_missing(f"{self.state}->creator_profile(tap_row_{why}:{label[:30]})")
            self.transitions.append({
                "from": self.state, "to": "creator_profile", "ok": False, "reason": f"row_{why}",
            })
            return
        landing = ("creator_profile", "creator_videos", "creator_shorts") if self.app == "youtube" else ("creator_profile",)
        matches: list[tuple[int, str, FrameEntry, CreatorIdentity]] = []
        for st in landing:
            for frame in self.session.surfaces.get(st, []):
                pid = _profile_identity(self.app, frame.elements, height)
                if pid is not None and ident.matches_row(self.app, pid):
                    matches.append((frame.index, st, frame, pid))
        shown = sorted(ident.handles | ident.names)[:1]
        if not matches:
            self._note_missing(f"{self.state}->creator_profile(row_not_captured:{shown[0] if shown else label[:30]})")
            self.transitions.append({
                "from": self.state, "to": "creator_profile", "ok": False, "reason": "row_not_captured",
            })
            return
        matches.sort(key=lambda m: m[0])
        _idx, st, frame, pid = matches[0]
        self.creator = CreatorIdentity(ident.handles | pid.handles, ident.names | pid.names)
        if self._transition(st, push=True, reason=f"tap_creator:{(shown or [label])[0][:30]}"):
            self.page_idx = max(0, next((i for i, f in enumerate(self._frames_for(st)) if f is frame), 0))

    def _seed_author(self, entry: FrameEntry) -> str:
        key = self._seed_author_keys.get(entry.name)
        if key is None:
            player = _extract_player_key(self.app, entry.elements)
            key = player[0] if player else ""
            self._seed_author_keys[entry.name] = key
        return key

    def _next_seed_index(self) -> int | None:
        for i in range(self.seed_playback_idx + 1, len(self.session.seed_playback)):
            if self.creator is None or self.creator.owns_author(self._seed_author(self.session.seed_playback[i])):
                return i
        return None

    def _open_seed_tile(self, reason: str) -> None:
        if not self._has_state("seed_playback"):
            self._transition("seed_playback", push=True, reason=reason)
            return
        nxt = self._next_seed_index()
        if nxt is None:
            self._note_missing("seed_playback:exhausted_for_creator" if self.creator else "seed_playback:exhausted")
            return
        self.seed_playback_idx = nxt
        self._transition("seed_playback", push=True, reason=reason)

    def _handle_tap_element(self, el: Element) -> None:
        label = (el.text or el.desc or "").strip()
        low = label.casefold()
        rid = _rid_suffix(el)
        width, height = self._size
        state = self.state

        # Feed / Profile / Home navigation
        if self.in_feed_phase and low in {"reels", "for you", "shorts", "home"}:
            if self._transition("feed_sample", push=False, reason=f"feed_tab:{low}"):
                self.feed_idx = 0
                self.feed_nav_failed = False
                return
            if self.state != "feed_sample":
                self.feed_nav_failed = True
                return

        if low in {"profile", "you"} and state in {"home", "feed_sample", "other", "own_channel"}:
            self._transition("own_profile", push=True, reason=f"tap:{low}")
            return

        if self.app == "youtube" and state == "own_profile" and low == "view channel":
            self._transition("own_channel", push=True, reason="tap:view_channel")
            return

        if low == "home" and state in {"own_profile", "own_channel", "explore", "search_input", "results_top", "results_accounts", "results_users", "results_filtered", "creator_profile", "creator_reels", "creator_videos", "creator_shorts"}:
            self._transition("home", push=False, reason="tap:home")
            return

        if self.app == "instagram":
            if low in {"search and explore", "search"} and state in {"home", "own_profile", "feed_sample", "other"}:
                if self._has_state("explore"):
                    self._transition("explore", push=True, reason="tap:explore")
                else:
                    self._transition("search_input", push=True, reason="tap:search")
                return
            if state == "explore" and (rid in SEARCH_EDIT_IDS or "search" in low):
                self._transition("search_input", push=True, reason="tap:search_box")
                return
            if state == "search_input" and rid in {"row_search_keyword_title", "row_search_user_username"} and label:
                # A suggestion row runs the search for the row text, never for an earlier typed query.
                self.typed_query = label
                self._submit_query(label)
                return
            if state in {"results_top", "results_accounts"} and low == "accounts":
                self._transition("results_accounts", push=False, reason="tap:accounts_tab")
                return
            if state in {"results_accounts", "results_top"} and rid in IG_ROW_RIDS:
                self._open_creator_from_row(el)
                return
            if state == "creator_profile" and low == "reels":
                self._transition("creator_reels", push=True, reason="tap:creator_reels_tab")
                return
            if state == "creator_reels" and low == "grid view":
                self._transition("creator_profile", push=False, reason="tap:grid_view")
                return
            if state in {"creator_profile", "creator_reels"} and _is_profile_tile(self.app, el, width, height):
                self._open_seed_tile("tap:reel_tile")
                return

        elif self.app == "tiktok":
            if (low == "search" or rid in {"kfv", "b_8"}) and state in {"home", "own_profile", "feed_sample", "other"}:
                self._transition("search_input", push=True, reason="tap:tt_search")
                return
            if state == "search_input" and low == "search":
                self.on_submit()
                return
            if state in {"results_top", "results_users"} and low == "users":
                self._transition("results_users", push=False, reason="tap:users_tab")
                return
            if state in {"results_users", "results_top"} and (
                rid in TT_ROW_RIDS
                or (
                    not label
                    and el.clickable
                    and height * 0.10 < el.center[1] < height * 0.90
                    and (el.bounds[2] - el.bounds[0]) >= width * 0.5
                )
            ):
                self._open_creator_from_row(el)
                return
            if state in {"results_users", "results_top"} and low == "retry":
                self._note_missing(f"{state}->{state}(tap_retry_not_captured)")
                return
            if state == "creator_profile" and _is_profile_tile(self.app, el, width, height):
                self._open_seed_tile("tap:tt_video_tile")
                return

        elif self.app == "youtube":
            if (low == "search" or rid == "menu_item_1") and state in {"home", "own_profile", "own_channel", "feed_sample", "other"}:
                self._transition("search_input", push=True, reason="tap:yt_search")
                return
            if state == "search_input" and rid == "text" and el.bounds[1] > 200 and label:
                self.typed_query = label
                self._submit_query(label)
                return
            if state in {"results_top", "results_filtered"} and low == "more options" and el.center[1] < height * 0.12:
                self._transition("yt_filter_menu", push=True, reason="tap:more_options")
                return
            if state == "yt_filter_menu" and low == "search filters":
                self.picked_filter_type = ""
                self._transition("yt_filter_sheet", push=True, reason="tap:search_filters")
                return
            if state in {"yt_filter_sheet", "yt_filter_sheet_selected"} and (low == "type" or self._type_spinner(el)):
                self._transition("yt_filter_type_picker", push=True, reason="tap:filter_type")
                return
            if state == "yt_filter_type_picker" and low in {"all", "videos", "shorts", "channels", "channel", "playlists", "movies"}:
                choice = "channels" if low == "channel" else low
                if choice == "all":
                    self._note_missing("yt_filter_type_picker->yt_filter_sheet(type_all_is_unfiltered)")
                    return
                frames = self.session.surfaces.get("yt_filter_sheet_selected", [])
                match = next(
                    (f for f in frames if _yt_sheet_type(_app_elements(f.elements)) == choice),
                    None,
                )
                if match is None:
                    self._note_missing(f"yt_filter_type_picker->yt_filter_sheet_selected(type_not_captured:{choice})")
                    self.transitions.append({
                        "from": state, "to": "yt_filter_sheet_selected", "ok": False,
                        "reason": f"missing_capture:type_not_captured:{choice}",
                    })
                    return
                self.picked_filter_type = choice
                if self._transition("yt_filter_sheet_selected", push=False, reason=f"tap:filter_{choice}"):
                    self.page_idx = frames.index(match)
                return
            if state in {"yt_filter_sheet", "yt_filter_sheet_selected"} and low == "apply":
                entry = self._current_entry()
                sheet_type = _yt_sheet_type(_app_elements(entry.elements)) if entry is not None else ""
                if state != "yt_filter_sheet_selected" or sheet_type in {"", "all"}:
                    self._note_missing("yt_filter_sheet->results_filtered(apply_without_selected_type)")
                    self.transitions.append({
                        "from": state, "to": "results_filtered", "ok": False,
                        "reason": "missing_capture:apply_without_selected_type",
                    })
                    return
                if self.picked_filter_type and sheet_type != self.picked_filter_type:
                    self._note_missing(f"yt_filter_sheet_selected->results_filtered(type_mismatch:{sheet_type}!={self.picked_filter_type})")
                    return
                if self._transition("results_filtered", push=False, reason=f"tap:filter_apply:{sheet_type}"):
                    self.picked_filter_type = ""
                return
            if (
                state == "results_top" and low in {"channels", "shorts"}
                and height * 0.08 < el.center[1] < height * 0.84
            ):
                self._transition("results_filtered", push=False, reason=f"tap:chip_{low}")
                return
            if state in {"results_top", "results_filtered"} and height * 0.08 < el.center[1] < height * 0.84:
                desc = (el.desc or "").casefold()
                if low.startswith(("go to channel", "view channel")):
                    self._open_creator_from_row(el)
                    return
                if re.search(r"play (?:video|short)", desc):
                    ident, why = _row_identity(self.app, self._visible_elements(), el, height)
                    if ident is None:
                        self._note_missing(f"{state}->seed_playback(tap_card_{why}:{label[:30]})")
                        return
                    self.creator = ident
                    self._open_seed_tile("tap:yt_result_card")
                    return
            if (
                state in {"creator_profile", "creator_videos", "creator_shorts"} and low in {"shorts", "videos"}
                and f"creator_{low}" != state and el.center[1] < height * 0.84
            ):
                self._transition(f"creator_{low}", push=True, reason=f"tap:yt_creator_{low}")
                return
            if state in {"creator_profile", "creator_shorts", "creator_videos"} and _is_profile_tile(self.app, el, width, height):
                self._open_seed_tile("tap:yt_video_tile")
                return

    def tap(self, element: Element) -> None:
        self._audit("tap", label=element.text or element.desc, point=element.center)
        if self._check_forbidden(element):
            raise SessionCutoff("write_guard", "refused a protected screen control in replay")
        self._handle_tap_element(element)

    def tap_xy(self, x: int, y: int, **_kwargs: Any) -> None:
        self._audit("tap_xy", point=(x, y))
        hits = [
            e for e in self.current
            if e.bounds[0] <= x < e.bounds[2] and e.bounds[1] <= y < e.bounds[3]
        ]
        # Prefer smallest enclosing clickable/labeled element
        hits.sort(key=lambda e: (not e.clickable, (e.bounds[2] - e.bounds[0]) * (e.bounds[3] - e.bounds[1])))
        if not hits:
            self.missing_transitions.append(f"tap_xy_miss:{self.state}@({x},{y})")
            return
        target = hits[0]
        if self._check_forbidden(target):
            raise SessionCutoff("write_guard", "refused a protected coordinate in replay")
        self._handle_tap_element(target)

    def clear_field(self, **_kwargs: Any) -> None:
        self._audit("clear_field")
        self.typed_query = ""

    def type_text(self, text: str, **_kwargs: Any) -> None:
        self._audit("type_text", label=text)
        self.typed_query = text

    def set_text(self, text: str) -> None:
        self._audit("set_text", label=text)
        self.typed_query = text

    def hide_keyboard(self) -> None:
        self._audit("hide_keyboard")

    def on_submit(self) -> None:
        self._audit("submit_search", label=self.typed_query)
        self._submit_query(self.typed_query)

    def swipe_up(self) -> None:
        self._audit("swipe_up")
        self._advance_scroll()

    def swipe_curve(self, _plan: Any) -> None:
        self._audit("swipe_curve")
        self._advance_scroll()

    def _advance_scroll(self) -> None:
        if self.in_feed_phase and self.state != "feed_sample":
            # A failed feed-tab navigation must never turn a swipe into seed or other playback.
            self._note_missing(f"feed_swipe:{self.state}->feed_sample", once=True)
            return
        if self.state == "seed_playback":
            nxt = self._next_seed_index()
            if nxt is not None:
                self.seed_playback_idx = nxt
                self.transitions.append({"from": "seed_playback", "to": "seed_playback", "ok": True, "reason": f"next_video:{self.seed_playback_idx}"})
            else:
                self.missing_transitions.append("seed_playback:end_of_captured_videos")
            return
        if self.state == "feed_sample":
            if self.feed_idx + 1 < len(self.session.feed_sample):
                self.feed_idx += 1
            return
        frames = self._frames_for(self.state)
        if self.page_idx + 1 < len(frames):
            self.page_idx += 1

    def press_back(self) -> None:
        self._audit("press_back")
        if self.nav_stack:
            prev_state, prev_page = self.nav_stack.pop()
            self.transitions.append({"from": self.state, "to": prev_state, "ok": True, "reason": "press_back"})
            self.state = prev_state
            self.page_idx = prev_page
        elif self._has_state("home"):
            self._transition("home", push=False, reason="press_back_home")


class SessionMetricCollector:
    """Pairs real driver search/watch execution with strict nsf2_metrics.score() events."""

    def __init__(self, worker: Any, *, is_search_stream: bool = False) -> None:
        self.worker = worker
        self.is_search_stream = is_search_stream
        self.metric_events: list[dict[str, Any]] = []
        self.watch_evidence = WatchEvidence(worker)
        driver = worker.driver
        orig_watch = driver.watch_slice_loop
        orig_emit = driver.emit
        self._last_watch_snapshot: dict[str, Any] | None = None

        def wrapped_watch(seconds: float) -> float:
            self._last_watch_snapshot = None
            item = driver.item
            long_form = bool(item and item.get("long_form"))
            before_els = filter_app_elements(worker.screen.elements())
            before_id = playback_identity(worker, before_els, long_form=long_form)
            before_ad = has_ad(before_els)
            extra_authors = set(reel_authors(before_els)) if worker.spec.platform == "instagram" else set()
            if worker.spec.platform == "tiktok":
                post_time = next((strip_bidi(e.text).casefold() for e in before_els if _rid_suffix(e) == "tv_post_time" and e.text), "")
                music = next((strip_bidi(e.text).casefold() for e in before_els if _rid_suffix(e) == "ptm" and e.text), "")
            else:
                post_time, music = "", ""

            spent = orig_watch(seconds)

            after_els = filter_app_elements(worker.screen.elements())
            after_id = playback_identity(worker, after_els, long_form=long_form)
            verified = bool(
                before_id is not None
                and after_id is not None
                and after_id == before_id
                and seconds > 0
                and spent >= 0
                and not before_ad
                and not has_ad(after_els)
            )
            vid = ""
            niche_text = None
            if before_id is not None:
                author, caption = before_id
                vid = stable_target_id(worker.spec.platform, author, f"{caption}|{post_time}|{music}")
                sig = extract_niche_signals(
                    worker.spec.platform,
                    before_els,
                    creator=author,
                    caption=caption,
                    screen_size=worker.screen.size() if hasattr(worker.screen, "size") else (1080, 2460),
                )
                niche_text = bool(
                    creators.is_niche(
                        sig.text or f"{author} {caption}",
                        "vtubers",
                        creator_handle=author,
                    )
                )

            self._last_watch_snapshot = {
                "video_id": vid,
                "author": before_id[0] if before_id else "",
                "caption": before_id[1] if before_id else "",
                "extra_authors": extra_authors,
                "verified_playback": verified,
                "eligible": verified,
                "is_niche_text": niche_text,
                "seconds": float(max(0.0, spent)),
                "completed_slice": bool(seconds > 0 and spent >= seconds),
            }
            return spent

        def wrapped_emit(event: dict[str, Any]) -> None:
            t = event.get("t")
            if t == "search":
                self.metric_events.append({
                    "kind": "search",
                    "phase": "search_stream" if self.is_search_stream else "seed",
                })
            elif t == "seed_watch":
                snap = self._last_watch_snapshot
                if snap is not None:
                    handle = norm_handle_strict(event.get("handle") or "")
                    vname = self.watch_evidence.verified_names.get(handle, "")
                    author = snap["author"]
                    attributed = handle in self.watch_evidence.opened_allowed and (
                        author == handle
                        or handle in snap["extra_authors"]
                        or (bool(vname) and strip_bidi(author).casefold() == vname)
                    )
                    is_niche: bool | None = snap["is_niche_text"]
                    if attributed and (event.get("full_watch") is True or event.get("kind") == "long"):
                        is_niche = True
                    self.metric_events.append({
                        "kind": "watch",
                        "video_id": snap["video_id"],
                        "verified_playback": bool(snap["verified_playback"] and snap["completed_slice"]),
                        "full_watch": bool(event.get("full_watch") is True and snap["verified_playback"] and snap["completed_slice"]),
                        "is_niche": is_niche,
                        "eligible": bool(snap["eligible"] and attributed),
                        "seconds": snap["seconds"],
                        "phase": "seed",
                    })
                self._last_watch_snapshot = None
            elif t == "search_stream_item":
                snap = self._last_watch_snapshot
                if snap is not None:
                    self.metric_events.append({
                        "kind": "watch",
                        "video_id": snap["video_id"],
                        "verified_playback": bool(snap["verified_playback"] and snap["completed_slice"]),
                        "full_watch": bool(event.get("full_watch") is True and snap["verified_playback"] and snap["completed_slice"]),
                        "is_niche": snap["is_niche_text"],
                        "eligible": bool(snap["eligible"]),
                        "seconds": snap["seconds"],
                        "phase": "search_stream",
                    })
                self._last_watch_snapshot = None
            orig_emit(event)

        driver.watch_slice_loop = wrapped_watch
        driver.emit = wrapped_emit


def _seed_target_for_capture(app: str, session: CapturedSessionIndex) -> Any | None:
    """Return the matching production allowlisted SeedTarget for the capture's recorded query/profile."""
    targets = pick_seed_targets("vtubers", app)
    if not targets:
        return None
    recorded_handles = {
        norm_handle_strict(p.get("expected") or p.get("actual") or "")
        for p in session.recorded_profiles
    } - {""}
    recorded_queries = {q.strip().casefold() for q in session.recorded_queries if q.strip()}

    for target in targets:
        all_h = [norm_handle_strict(h) for h in (target.handle, *target.alternate_handles)]
        matched_h = next((h for h in all_h if h in recorded_handles), "")
        if matched_h:
            return replace(
                target,
                handle=matched_h,
                alternate_handles=tuple(h for h in (target.handle, *target.alternate_handles) if norm_handle_strict(h) != matched_h),
            )
        if target.query.strip().casefold() in recorded_queries:
            return target
    return None


def replay_probe_capture(folder: Path, source: str, *, sample_feed: int = 20) -> dict[str, Any]:
    """Run one whole-session action-driven offline replay against a live probe capture."""
    session = index_probe_capture(folder, source)
    result = CaseResult(
        name=session.case_name,
        app=session.app,
        kind=session.recorded_kind,
        vpn_drops=session.recorded_vpn_drops,
    )
    result.checkpoints["source"] = source
    result.checkpoints["evidence_kind"] = "observed"
    result.checkpoints["capture_dir"] = str(folder)
    result.checkpoints["frames_total"] = session.frames_total
    result.checkpoints["seed_playback_captured"] = len(session.seed_playback)
    result.checkpoints["feed_sample_captured"] = len(session.feed_sample)
    result.checkpoints["invalid_dumps"] = list(session.invalid_dumps)
    result.checkpoints["missing_evidence"] = list(session.missing_evidence)
    result.checkpoints["recorded_stop_reason"] = session.recorded_stop_reason

    if session.app not in RUNNERS:
        result.reason = f"unsupported app {session.app!r}"
        return {
            **asdict(result),
            "source": source,
            "evidence_kind": "observed",
            "metrics": {**nsf2_metrics.score([]), "available": True},
            "recorded": dict(session.recorded),
        }

    if session.frames_total == 0:
        result.reason = "no saved UI frames in capture"
        return {
            **asdict(result),
            "source": source,
            "evidence_kind": "observed",
            "metrics": {**nsf2_metrics.score([]), "available": True},
            "recorded": dict(session.recorded),
        }

    clock = SimClock()
    phone = CaptureSessionPhone(session.app, clock)
    screen = CaptureSessionScreen(session, clock, allow_writes=False)
    phone.screen_ref = screen

    is_stream = session.recorded_kind == "search_stream"
    spec = build_vtubers_spec(
        session.app,
        watch_time_s=240,
        **({"queries": ["hololive", "vtuber"]} if is_stream else {}),
    )
    spec.search_stream = is_stream
    spec.account_handle = HANDLES[session.app]
    spec.niche_searches = 1

    emitted: list[dict[str, Any]] = []
    failure = ""
    start_wall = datetime(2026, 12, 15, 2, 0, 0, tzinfo=WIB)

    def wall_now() -> datetime:
        return start_wall + timedelta(seconds=clock.now() - 1000.0)

    with TemporaryDirectory(prefix="nsf2_replay_") as tmp_dir:
        tmp_path = Path(tmp_dir)
        spec.job_id = session.case_name
        driver = WarmupSessionDriver(
            spec,
            phone,
            screen,
            emitted.append,
            clock=clock.now,
            sleep=clock.sleep,
            wall_clock=wall_now,
            search_ledger_path=tmp_path / "ledger.json",
        )
        driver.rng.seed(0)
        worker = RUNNERS[session.app](driver)
        # Keep any creator history/miss files strictly inside tmp_dir.
        if hasattr(worker, "_seed_history_path"):
            worker._seed_history_path = lambda: tmp_path / f"{session.app}_seed_history.json"  # type: ignore[method-assign]
        if hasattr(worker, "_seed_miss_history_path"):
            worker._seed_miss_history_path = lambda: tmp_path / f"{session.app}_seed_miss.json"  # type: ignore[method-assign]

        collector = SessionMetricCollector(worker, is_search_stream=is_stream)
        seed_start = clock.now()

        try:
            driver.check_environment(screen.elements())
            driver.handle = probe_account(worker)
            if is_stream:
                worker._run_search_stream(deadline=wall_now() + timedelta(seconds=210))
            else:
                matched_target = _seed_target_for_capture(session.app, session)
                if matched_target is not None:
                    # Run the real _seed_creator/_seed_channel for the allowlisted target
                    # that was actually queried in this capture.
                    seed_deadline = clock.now() + MAX_SEED_PHASE_S
                    if session.app == "youtube":
                        worker._seed_channel(matched_target, seed_deadline_t=seed_deadline)
                    else:
                        worker._seed_creator(matched_target, seed_deadline_t=seed_deadline)
                else:
                    worker._run_seed_phase()
        except (RuntimeError, NeedsHuman, NonRecoverableStop) as exc:
            failure = getattr(exc, "reason_code", "") or str(exc) or type(exc).__name__

        result.seed_time = round(max(0.0, clock.now() - seed_start), 2)
        collector.watch_evidence.score(result)
        if is_stream:
            result.checkpoints["verified_search_stream_watches"] = len(collector.watch_evidence.stream_verified)

        # Post-seed feed phase on captured feed_sample frames (if any)
        if sample_feed > 0 and session.feed_sample:
            screen.in_feed_phase = True
            try:
                sample_probe_feed(
                    worker,
                    result,
                    sample_feed,
                    deadline=wall_now() + timedelta(seconds=120),
                    now=wall_now,
                )
            except (RuntimeError, NeedsHuman, NonRecoverableStop) as exc:
                result.checkpoints["feed_error"] = getattr(exc, "reason_code", "") or str(exc)

    metrics = {**nsf2_metrics.score(collector.metric_events), "available": True}

    # Strict pass/fail verdict: never hide recorded fatal stops, invalid dumps, or missing playback.
    if is_stream:
        verified_stream = result.checkpoints.get("verified_search_stream_watches", 0)
        stream_ok = result.search_ok and verified_stream >= 3
        result.passed = bool(
            (stream_ok or result.passed)
            and not failure
            and not session.recorded_stop_reason
            and not session.invalid_dumps
            and not result.wrong_profiles
        )
    else:
        result.passed = bool(
            result.passed
            and not failure
            and not session.recorded_stop_reason
            and not session.invalid_dumps
            and not result.wrong_profiles
        )

    if session.recorded_stop_reason and not failure:
        result.reason = f"recorded live stop: {session.recorded_stop_reason}"
    elif failure:
        result.reason = failure
    elif result.wrong_profiles:
        result.reason = f"wrong profile opened: {', '.join(result.wrong_profiles)}"
    elif result.passed:
        result.reason = "three distinct verified watches in whole-session replay"
    elif is_stream:
        v = result.checkpoints.get("verified_search_stream_watches", 0)
        result.reason = f"{v}/3 distinct verified niche search-stream watches"
    elif not result.search_ok:
        result.reason = "seed search did not succeed"
    else:
        result.reason = f"{result.verified_seeds}/3 distinct verified seed watches"

    if session.invalid_dumps:
        result.reason += f"; invalid dumps: {', '.join(session.invalid_dumps)}"

    result.checkpoints["actions_count"] = len(screen.actions)
    result.checkpoints["transitions"] = screen.transitions
    result.checkpoints["missing_transitions"] = screen.missing_transitions
    result.checkpoints["forbidden_attempts"] = screen.forbidden_attempts
    result.checkpoints["frames_read_distinct"] = len(screen.frame_reads)

    return {
        **asdict(result),
        "source": source,
        "evidence_kind": "observed",
        "metrics": metrics,
        "recorded": dict(session.recorded),
    }


def _metrics_from_legacy_or_s11(case: dict[str, Any]) -> dict[str, Any]:
    """Return unavailable metrics when no per-item watch evidence exists.

    S11 and legacy CaseResults keep only totals (counts and summed seconds).
    Never invent video IDs, watch events, or fallback durations from totals.
    Modeled legacy outcome checks stay in the case fields outside metrics.
    """
    checkpoints = case.get("checkpoints") or {}
    per_item = case.get("metric_events") or checkpoints.get("metric_events")
    if per_item is None:
        per_item = case.get("watch_events") or checkpoints.get("watch_events")
    if isinstance(per_item, list) and per_item:
        try:
            metrics = nsf2_metrics.score(per_item)
        except (TypeError, ValueError):
            pass
        else:
            return {**metrics, "available": True}
    metrics = nsf2_metrics.score([])
    metrics["available"] = False
    metrics["unavailable_reason"] = "no_per_item_evidence"
    return metrics


def _aggregate_recorded(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Sum raw recorded-event counters for a group of cases; never verified credit."""
    available_rows = [
        c for c in rows
        if isinstance(c.get("recorded"), dict) and c["recorded"].get("available")
    ]
    totals = unavailable_recorded_summary()
    totals["available"] = bool(available_rows)
    totals["cases_with_events"] = len(available_rows)
    totals["cases_without_events"] = len(rows) - len(available_rows)
    for key in (
        "searches",
        "search_attempts",
        "step_search_events",
        "search_replies",
        "reported_seed_watches",
        "reported_full",
        "reported_partial",
        "seed_watch_full",
        "seed_watch_partial",
    ):
        totals[key] = sum(int(c["recorded"].get(key, 0)) for c in available_rows)
    totals["reported_watch_s"] = round(
        sum(float(c["recorded"].get("reported_watch_s", 0.0)) for c in available_rows), 3
    )
    totals["verified_watches"] = 0
    totals["verified_credit"] = 0
    totals["playback_corroborated"] = False
    return totals


def _aggregate_recorded_by_app(cases: list[dict[str, Any]], apps: list[str]) -> dict[str, dict[str, Any]]:
    return {
        app: _aggregate_recorded([c for c in cases if c["app"] == app])
        for app in apps
    }


CANONICAL_ROLES = ("seed", "search_stream", "guard", "feed", "negative_feed", "health")
_FAILURE_SNAPSHOT_STEMS = frozenset({"search-failed", "ig-seed-zero-watches", "event-seed_phase_done"})
_FRAME_NUM_RE = re.compile(r"(\d+)$")


def _is_failure_snapshot_name(stem: str) -> bool:
    """True for failure/end-of-run snapshots that must never be reused as initial search results."""
    return stem.startswith("fail_") or stem in _FAILURE_SNAPSHOT_STEMS


def _is_post_capture_sidecar(path: Path) -> bool:
    """Ignore SQLite WAL/SHM sidecars touched after capture when computing capture chronology."""
    low = path.name.casefold()
    return low.endswith(".db-shm") or low.endswith(".db-wal")


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _read_log_file(path: Path) -> tuple[str, str]:
    raw = path.read_bytes()
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16", errors="replace"), "utf-16"
    return raw.decode("utf-8", errors="replace"), "utf-8"


def _mtime_wib(ts: float | None) -> str:
    if ts is None:
        return ""
    return datetime.fromtimestamp(ts, WIB).strftime("%Y-%m-%d %H:%M:%S")


def _frame_sort_key(stem: str, mtime: float, name: str) -> tuple[float, int, str]:
    match = _FRAME_NUM_RE.search(stem)
    num = int(match.group(1)) if match else 0
    return (mtime, num, name)


def _s11_log_paths(folder: Path) -> list[Path]:
    found: list[Path] = []
    seen: set[Path] = set()
    candidates = [
        *([p for p in folder.rglob("*.log") if p.is_file()] if folder.is_dir() else []),
        folder.with_suffix(".log"),
        folder.with_suffix(".run.log"),
    ]
    for path in candidates:
        if path.is_file() and path not in seen:
            seen.add(path)
            found.append(path)
    return sorted(found)


def _collect_s11_provenance(
    folder: Path,
    s11_dir: Path,
    role: str,
) -> tuple[dict[str, Any], dict[str, list[Element]], dict[str, str], list[str], list[str], str, int]:
    """Compute S11 capture provenance, hashes, and chronological frame order directly from disk."""
    if not folder.is_dir():
        prov: dict[str, Any] = {
            "dir": folder.name,
            "role": role,
            "missing_dir": True,
            "empty_dir": False,
            "chronology_rank": None,
            "capture_start_mtime": None,
            "capture_start_wib": "",
            "capture_end_wib": "",
            "ui_frame_count": 0,
            "frames": [],
            "observed_edges": [],
            "modeled_prefix_steps": [],
            "has_modeled_prefix": False,
            "failure_snapshots_present": [],
            "failure_snapshots_reused_as_results": [],
            "rejected_chronology_edges": [],
            "logs": [],
            "screenshots": [],
            "provenance_sha256": "",
            "unavailable_reason": "capture_dir_missing",
        }
        return prov, {}, {}, [], [], "", 0

    all_files = sorted(p for p in folder.rglob("*") if p.is_file())
    empty_dir = len(all_files) == 0
    logs = _s11_log_paths(folder)
    log_records: list[dict[str, Any]] = []
    log_parts: list[str] = []
    capture_mtimes: list[float] = []
    hash_inputs: list[tuple[str, str]] = []

    for log_path in logs:
        text, enc = _read_log_file(log_path)
        log_parts.append(text)
        sha = _sha256_file(log_path)
        mtime = log_path.stat().st_mtime
        rel = log_path.relative_to(s11_dir).as_posix()
        capture_mtimes.append(mtime)
        hash_inputs.append((rel, sha))
        log_records.append({
            "rel_path": rel,
            "sha256": sha,
            "encoding": enc,
            "mtime_wib": _mtime_wib(mtime),
        })

    log_text = "\n".join(log_parts)
    vpn_drops = count_vpn_drops(log_text)

    frames_by_name: dict[str, list[Element]] = {}
    dump_sources: dict[str, str] = {}
    frame_records: list[dict[str, Any]] = []
    screenshots: list[dict[str, Any]] = []
    artifacts: list[str] = []
    invalid: list[str] = []

    for path in all_files:
        if _is_post_capture_sidecar(path):
            continue
        mtime = path.stat().st_mtime
        rel = path.relative_to(s11_dir).as_posix()
        sha = _sha256_file(path)
        capture_mtimes.append(mtime)
        hash_inputs.append((rel, sha))

        suffix = path.suffix.lower()
        if suffix == ".png":
            screenshots.append({
                "rel_path": rel,
                "sha256": sha,
                "mtime_wib": _mtime_wib(mtime),
            })
            continue
        if suffix not in {".json", ".xml"}:
            continue
        try:
            elements = load_dump(path)
        except (ValueError, TypeError, OSError, ElementTree.ParseError) as exc:
            invalid.append(f"{path.name}: {type(exc).__name__}")
            continue
        if elements is None or (not elements and path.stem in {"feed_items", "result"}):
            artifacts.append(path.name)
            continue
        stem = path.stem
        if stem in frames_by_name:
            stem = path.relative_to(folder).with_suffix("").as_posix()
        frames_by_name[stem] = elements
        dump_sources[stem] = rel
        frame_records.append({
            "name": path.name,
            "stem": stem,
            "rel_path": rel,
            "mtime": mtime,
            "mtime_wib": _mtime_wib(mtime),
            "sha256": sha,
            "nodes": len(elements),
            "is_failure_snapshot": _is_failure_snapshot_name(stem),
        })

    frame_records.sort(key=lambda r: _frame_sort_key(r["stem"], r["mtime"], r["name"]))
    ordered_frames = {r["stem"]: frames_by_name[r["stem"]] for r in frame_records}

    if empty_dir:
        dir_mtime = folder.stat().st_mtime
        capture_mtimes.append(dir_mtime)

    start_mtime = min(capture_mtimes) if capture_mtimes else None
    end_mtime = max(capture_mtimes) if capture_mtimes else None

    observed_edges: list[dict[str, Any]] = []
    for prev_rec, next_rec in zip(frame_records, frame_records[1:]):
        observed_edges.append({
            "from": prev_rec["name"],
            "to": next_rec["name"],
            "from_sha256": prev_rec["sha256"],
            "to_sha256": next_rec["sha256"],
            "delta_s": round(max(0.0, next_rec["mtime"] - prev_rec["mtime"]), 3),
            "kind": "observed",
        })

    provenance_sha256 = (
        hashlib.sha256("\n".join(f"{r}:{h}" for r, h in sorted(hash_inputs)).encode("utf-8")).hexdigest()
        if hash_inputs
        else ""
    )

    prov = {
        "dir": folder.name,
        "role": role,
        "missing_dir": False,
        "empty_dir": empty_dir,
        "chronology_rank": None,
        "capture_start_mtime": start_mtime,
        "capture_start_wib": _mtime_wib(start_mtime),
        "capture_end_wib": _mtime_wib(end_mtime),
        "ui_frame_count": len(frame_records),
        "frames": [
            {
                "name": r["name"],
                "stem": r["stem"],
                "rel_path": r["rel_path"],
                "mtime_wib": r["mtime_wib"],
                "sha256": r["sha256"],
                "nodes": r["nodes"],
                "is_failure_snapshot": r["is_failure_snapshot"],
            }
            for r in frame_records
        ],
        "observed_edges": observed_edges,
        "modeled_prefix_steps": [],
        "has_modeled_prefix": False,
        "failure_snapshots_present": [r["stem"] for r in frame_records if r["is_failure_snapshot"]],
        "failure_snapshots_reused_as_results": [],
        "rejected_chronology_edges": [],
        "logs": log_records,
        "screenshots": screenshots,
        "provenance_sha256": provenance_sha256,
        "unavailable_reason": "empty_capture_dir" if empty_dir else "",
    }
    return prov, ordered_frames, dump_sources, artifacts, invalid, log_text, vpn_drops


class ChronologicalS11Screen(CapturedScreen):
    """S11 capture screen that forbids failure-snapshot reuse, synthetic filter menus, and reverse jumps."""

    def __init__(
        self,
        result: CaseResult,
        frames: dict[str, list[Element]],
        clock: SimClock,
        *,
        frame_order: dict[str, int],
    ) -> None:
        self.frame_order = dict(frame_order)
        self.rejected_chronology_edges: list[dict[str, Any]] = []
        self.failure_snapshots_reused_as_results: list[str] = []
        super().__init__(result, frames, clock)
        # Never fabricate synthetic YouTube filter menu/type/channel/apply screens.
        self.modeled = {}

    def _search_results_frame(self) -> str:
        # Only non-failure initial search results are eligible (never fail_* or search-failed).
        if self.result.name.startswith("s11_ig2") and "find_0" in self.frames:
            return "find_0"
        return ""

    def show(self, name: str, state: str) -> None:
        if (
            self.capture in self.frame_order
            and name in self.frame_order
            and self.frame_order[name] < self.frame_order[self.capture]
        ):
            self.rejected_chronology_edges.append({
                "from": self.capture,
                "to": name,
                "reason": "reverse_chronology",
            })
            return
        super().show(name, state)


def _run_s11_capture(folder: Path, s11_dir: Path, app: str, *, sample_feed: int) -> dict[str, Any]:
    """Run one S11 directory with real chronological provenance, hashes, and no failure-snapshot reuse."""
    name, kind = CASES.get(folder.name, (folder.name.replace("-", "_"), "unknown"))
    result = CaseResult(f"s11_{name}", app, kind)
    prov, frames, dump_sources, artifacts, invalid, log_text, vpn_drops = _collect_s11_provenance(
        folder, s11_dir, kind
    )
    result.vpn_drops = vpn_drops
    all_sources: set[str] = set()
    if folder.is_dir():
        for p in folder.rglob("*"):
            if p.is_file():
                all_sources.add(p.relative_to(s11_dir).as_posix())
    for log_rec in prov["logs"]:
        all_sources.add(log_rec["rel_path"])
    result.sources = sorted(all_sources)

    audit = {
        stem: {"source": dump_sources[stem], "nodes": len(els), "reads": 0}
        for stem, els in frames.items()
    }
    result.checkpoints.update(
        dump_count=len(frames),
        frames=audit,
        result_artifacts=artifacts,
        invalid_dumps=invalid,
    )
    recorded_seed_time = re.search(r'"seed_phase_s"\s*:\s*(\d+(?:\.\d+)?)', log_text)
    if recorded_seed_time:
        result.checkpoints["recorded_seed_time_s"] = float(recorded_seed_time[1])

    def _finalize(
        *,
        route: list[str] | None = None,
        missing: list[str] | None = None,
        rejected_edges: list[dict[str, Any]] | None = None,
        reused_failures: list[str] | None = None,
    ) -> dict[str, Any]:
        result.checkpoints["frame_route"] = list(route or [])
        result.checkpoints["missing_continuations"] = list(missing or [])
        modeled_steps = _s11_modeled_prefix_steps(result.checkpoints)
        prov["modeled_prefix_steps"] = modeled_steps
        prov["has_modeled_prefix"] = bool(modeled_steps)
        prov["rejected_chronology_edges"] = list(rejected_edges or [])
        prov["failure_snapshots_reused_as_results"] = list(reused_failures or [])
        result.checkpoints["has_modeled_prefix"] = bool(modeled_steps)
        result.checkpoints["s11_provenance"] = prov
        return {**asdict(result), "provenance": prov}

    if prov["missing_dir"]:
        result.reason = "capture directory missing"
        return _finalize()

    if kind == "unknown":
        result.reason = "unmapped capture directory"
        return _finalize()

    if not frames:
        if result.name == "s11_yt_seed_s11f":
            result.reason = "recorded cold start lost the You tab; no saved UI frame"
        elif result.name == "s11_ig_seed_s11a" and "handle" in log_text.casefold():
            result.reason = "recorded account handle verification failure, with no saved UI frame"
        elif result.vpn_drops:
            result.reason = "VPN unavailable before the first screen"
        else:
            result.reason = "no saved UI frame"
        return _finalize()

    # Fail closed on seed captures that lack non-failure initial search/profile frames:
    # never reuse fail_*/search-failed as initial results and never fall back to legacy XML fixtures.
    if kind == "seed":
        has_ig_seed_surface = app == "instagram" and ("find_0" in frames or "ig-after-profile" in frames)
        if not has_ig_seed_surface:
            if result.vpn_drops:
                result.reason = "recorded VPN outage with no recovered seed session; failure snapshot not reused"
            elif "yt-after-filter" in frames:
                result.reason = "filtered result and OCR exist, but no captured channel/player follows; failure snapshot not reused"
            else:
                result.reason = "no non-failure initial search results captured; failure snapshot not reused"
            if invalid:
                result.reason = f"{result.reason}; unreadable dumps: {', '.join(invalid)}"
            return _finalize()

    frame_order = {rec["stem"]: idx for idx, rec in enumerate(prov["frames"])}
    clock = SimClock()
    phone = ReplayPhone(app, clock)
    screen = ChronologicalS11Screen(result, frames, clock, frame_order=frame_order)
    phone.screen_ref = screen

    class CaptureDriver(WarmupSessionDriver):
        def check_environment(self, elements=None):
            super().check_environment(elements)
            if result.vpn_drops and result.app == "instagram" and screen.read_counts.get("ig-after-profile"):
                result.checkpoints["vpn_stop_at"] = "ig-after-profile"
                raise SessionCutoff("vpn_dropped", "recorded VPN outage after the profile opened")

    driver = CaptureDriver(
        build_vtubers_spec(app),
        phone,
        screen,
        lambda _ev: None,
        clock=clock.now,
        sleep=screen.elapse,
    )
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
    for stem, row in audit.items():
        row["reads"] = screen.read_counts.get(stem, 0)

    return _finalize(
        route=screen.routes,
        missing=sorted(screen.missing),
        rejected_edges=screen.rejected_chronology_edges,
        reused_failures=screen.failure_snapshots_reused_as_results,
    )


def _run_s11_and_legacy_default(
    apps: list[str],
    s11_dir: Path,
    sample_feed: int,
    *,
    include_legacy: bool = True,
) -> dict[str, Any]:
    """Run S11 directories in real chronological order with provenance, plus optional legacy scenarios."""
    digest = frozen_checksum()
    try:
        folders = {p.name: p for p in s11_dir.iterdir() if p.is_dir()}
    except FileNotFoundError:
        folders = {}

    s11_cases: list[dict[str, Any]] = []
    for dir_name in sorted(CASES.keys() | folders.keys()):
        app = ALIASES.get(dir_name[:2])
        if app not in apps:
            if app is None:
                raise ValueError(f"unrecognized replay directory {dir_name!r}")
            continue
        folder = folders.get(dir_name, s11_dir / dir_name)
        s11_cases.append(_run_s11_capture(folder, s11_dir, app, sample_feed=sample_feed))

    # Order present S11 directories by real capture start mtime, with missing dirs after them.
    s11_cases.sort(
        key=lambda c: (
            bool(c["provenance"]["missing_dir"]),
            c["provenance"]["capture_start_mtime"]
            if c["provenance"]["capture_start_mtime"] is not None
            else float("inf"),
            c["provenance"]["dir"],
        )
    )
    rank = 0
    for case in s11_cases:
        if not case["provenance"]["missing_dir"]:
            rank += 1
            case["provenance"]["chronology_rank"] = rank

    legacy_cases: list[dict[str, Any]] = []
    if include_legacy:
        legacy_names = [name for name, cfg in REPLAY_SCENARIOS.items() if cfg["app"] in apps]
        legacy_cases = [asdict(run_legacy(name, sample_feed=sample_feed)) for name in legacy_names]

    return {
        "mode": "offline",
        "s11_dir": str(s11_dir),
        "frozen_niche_sha256": digest,
        "s11_directories": len(folders),
        "s11_selected": len(s11_cases),
        "legacy_selected": len(legacy_cases),
        "cases": s11_cases + legacy_cases,
    }


def run_s11_and_legacy_offline(apps: list[str], s11_dir: Path, sample_feed: int) -> dict[str, Any]:
    """Compatibility entry point (3 positional args) used by tests and callers."""
    return _run_s11_and_legacy_default(apps, s11_dir, sample_feed, include_legacy=True)


_DEFAULT_S11_RUNNER = run_s11_and_legacy_offline


def _aggregate_roles(cases: list[dict[str, Any]]) -> dict[str, dict[str, int]]:
    """Split pass/total counts by exact role without conflating non-seed roles into guard."""
    roles: dict[str, dict[str, int]] = {role: {"pass": 0, "total": 0} for role in CANONICAL_ROLES}
    for c in cases:
        kind = str(c.get("kind") or "unknown")
        bucket = roles.setdefault(kind, {"pass": 0, "total": 0})
        bucket["total"] += 1
        if c.get("passed"):
            bucket["pass"] += 1
    return roles


def _aggregate_group(cases: list[dict[str, Any]], apps: list[str]) -> dict[str, dict[str, Any]]:
    totals: dict[str, dict[str, Any]] = {}
    for app in apps:
        rows = [c for c in cases if c["app"] == app]
        roles = _aggregate_roles(rows)
        seed = [c for c in rows if c["kind"] in {"seed", "search_stream"}]
        guards = [c for c in rows if c["kind"] == "guard"]
        times = [c["seed_time"] for c in seed if c.get("seed_time") is not None]
        searches = sum(c["metrics"]["searches"] for c in rows)
        niche_watches = sum(c["metrics"]["niche_watches"] for c in rows)
        niche_s = sum(c["metrics"]["niche_watch_s"] for c in rows)
        all_s = sum(c["metrics"]["all_watch_s"] for c in rows)
        nwps = round(niche_watches / searches, 4) if searches > 0 else 0.0
        nws = round(niche_s / all_s, 4) if all_s > 0 else 0.0
        totals[app] = {
            "cases": len(rows),
            "seed_ok": sum(bool(c["passed"]) for c in seed),
            "seed_total": len(seed),
            "distinct_seed_creators": len({h for c in seed for h in c.get("verified_handles", [])}),
            "seed_time": round(mean(times), 2) if times else None,
            "searches": searches,
            "niche_watches": niche_watches,
            "niche_watches_per_search": nwps,
            "niche_watch_share": nws,
            "niche_watch_s": round(niche_s, 2),
            "all_watch_s": round(all_s, 2),
            "feed_hits": sum(int(c.get("feed_hits", 0)) for c in rows),
            "feed_total": sum(int(c.get("feed_total", 0)) for c in rows),
            "vpn_drops": sum(int(c.get("vpn_drops", 0)) for c in rows),
            "gate_guard_pass": sum(bool(c["passed"]) for c in guards),
            "gate_guard_total": len(guards),
            "roles": roles,
            "recorded": _aggregate_recorded(rows),
        }
    return totals


def run_nsf2_offline(
    apps: list[str],
    *,
    niche_dir: Path = DEFAULT_NICHE_DIR,
    main_nichebench_dir: Path = DEFAULT_MAIN_NICHEBENCH_DIR,
    s11_dir: Path = DEFAULT_S11_DIR,
    sample_feed: int = 20,
    include_legacy: bool = True,
) -> dict[str, Any]:
    """Run whole-session NSF2 offline replay across ALL 3 capture sources + modeled legacy."""
    digest = frozen_checksum()
    all_cases: list[dict[str, Any]] = []
    source_counts: dict[str, dict[str, Any]] = {}

    for src_name, src_path in (("niche", niche_dir), ("main_nichebench", main_nichebench_dir)):
        if not src_path.is_dir():
            source_counts[src_name] = {"path": str(src_path), "found_dirs": 0, "selected": 0, "missing_dir": True}
            continue
        dirs = sorted(p for p in src_path.iterdir() if p.is_dir())
        selected = 0
        for d in dirs:
            m = CAPTURE_DIR_RE.match(d.name)
            cap_app = m.group(1) if m else ""
            if cap_app and cap_app not in apps:
                continue
            selected += 1
            all_cases.append(replay_probe_capture(d, src_name, sample_feed=sample_feed))
        source_counts[src_name] = {"path": str(src_path), "found_dirs": len(dirs), "selected": selected, "missing_dir": False}

    # S11 + legacy via chronological provenance runner (or monkeypatched test double).
    if run_s11_and_legacy_offline is _DEFAULT_S11_RUNNER:
        s11_report = _run_s11_and_legacy_default(apps, s11_dir, sample_feed, include_legacy=include_legacy)
    else:
        s11_report = run_s11_and_legacy_offline(apps, s11_dir, sample_feed)
    s11_selected = 0
    legacy_selected = 0
    for case in s11_report["cases"]:
        is_legacy = case["name"] in REPLAY_SCENARIOS
        if is_legacy and not include_legacy:
            continue
        ck = case.get("checkpoints") or {}
        if is_legacy:
            src = "legacy"
            ev_kind = "modeled"
            legacy_selected += 1
        else:
            src = "s11"
            modeled_steps = _s11_modeled_prefix_steps(ck)
            has_modeled = bool(modeled_steps)
            ev_kind = "hybrid" if has_modeled else "observed"
            ck["has_modeled_prefix"] = has_modeled
            prov = case.get("provenance") or ck.get("s11_provenance")
            if isinstance(prov, dict):
                prov["modeled_prefix_steps"] = modeled_steps
                prov["has_modeled_prefix"] = has_modeled
            s11_selected += 1
        all_cases.append({
            **case,
            "source": src,
            "evidence_kind": ev_kind,
            "metrics": _metrics_from_legacy_or_s11(case),
            "recorded": unavailable_recorded_summary(),
        })

    s11_cases = [c for c in all_cases if c["source"] == "s11"]
    s11_roles = _aggregate_roles(s11_cases)
    s11_prov_summary: dict[str, Any] = {
        "source_dir": str(s11_dir),
        "available": s11_dir.is_dir(),
        "unavailable_reason": "" if s11_dir.is_dir() else "s11_dir_missing",
        "computed_at_runtime": True,
        "total_cases": len(s11_cases),
        "roles": s11_roles,
        "chronology_order": [
            c["provenance"]["dir"]
            for c in s11_cases
            if isinstance(c.get("provenance"), dict) and not c["provenance"].get("missing_dir")
        ],
        "empty_dirs": [
            c["provenance"]["dir"]
            for c in s11_cases
            if isinstance(c.get("provenance"), dict) and c["provenance"].get("empty_dir")
        ],
        "failure_snapshots_reused": sum(
            len(c["provenance"].get("failure_snapshots_reused_as_results") or [])
            for c in s11_cases
            if isinstance(c.get("provenance"), dict)
        ),
        "observed_cases": sum(c["evidence_kind"] == "observed" for c in s11_cases),
        "hybrid_cases": sum(c["evidence_kind"] == "hybrid" for c in s11_cases),
    }

    source_counts["s11"] = {
        "path": str(s11_dir),
        "found_dirs": s11_report["s11_directories"],
        "selected": s11_selected,
        "missing_dir": not s11_dir.is_dir(),
        "roles": s11_roles,
    }
    source_counts["legacy"] = {
        "path": "tests/fixtures/warmup_search (modeled)",
        "found_dirs": len(REPLAY_SCENARIOS),
        "selected": legacy_selected,
        "missing_dir": False,
    }

    # Order S11 cases first (in real chronological capture order) so existing CLI contracts stay intact.
    ordered_cases = (
        s11_cases
        + [c for c in all_cases if c["source"] == "niche"]
        + [c for c in all_cases if c["source"] == "main_nichebench"]
        + [c for c in all_cases if c["source"] == "legacy"]
    )
    observed_cases = [c for c in ordered_cases if c["evidence_kind"] == "observed"]
    hybrid_cases = [c for c in ordered_cases if c["evidence_kind"] == "hybrid"]
    modeled_cases = [c for c in ordered_cases if c["evidence_kind"] == "modeled"]

    by_source = {
        src: _aggregate_group([c for c in ordered_cases if c["source"] == src], apps)
        for src in ("niche", "main_nichebench", "s11", "legacy")
    }
    observed_apps = _aggregate_group(observed_cases, apps)
    recorded_cases = [
        c for c in ordered_cases
        if isinstance(c.get("recorded"), dict) and c["recorded"].get("available")
    ]

    return {
        "mode": "offline",
        "s11_dir": str(s11_dir),
        "s11_directories": s11_report["s11_directories"],
        "s11_selected": s11_selected,
        "legacy_selected": legacy_selected,
        "frozen_niche_sha256": digest,
        "sources": source_counts,
        "s11_provenance": s11_prov_summary,
        "apps": observed_apps,
        "observed": {
            "total_cases": len(observed_cases),
            "apps": observed_apps,
            "roles": _aggregate_roles(observed_cases),
        },
        "hybrid": {
            "total_cases": len(hybrid_cases),
            "apps": _aggregate_group(hybrid_cases, apps),
            "roles": _aggregate_roles(hybrid_cases),
        },
        "modeled": {
            "total_cases": len(modeled_cases),
            "apps": _aggregate_group(modeled_cases, apps),
            "roles": _aggregate_roles(modeled_cases),
        },
        "recorded": {
            "source": "events.json raw live probe reports (no verified credit)",
            "total_cases": len(recorded_cases),
            "apps": _aggregate_recorded_by_app(recorded_cases, apps),
        },
        "by_source": by_source,
        "cases": ordered_cases,
    }


def _pct(num: float, denom: float) -> str:
    return f"{100.0 * num / denom:.1f}%" if denom else "-"


def _format_table(title: str, app_totals: dict[str, dict[str, Any]]) -> list[str]:
    lines = [
        title,
        "app       | seed_ok         | nw/search | niche_w/s | niche_watch_share        | feed_niche    | vpn_drops | gate/guard",
        "----------+-----------------+-----------+-----------+--------------------------+---------------+-----------+-----------",
    ]
    for app, row in app_totals.items():
        seed = f"{row['seed_ok']}/{row['seed_total']} {_pct(row['seed_ok'], row['seed_total'])}"
        nwps = f"{row['niche_watches_per_search']:.2f}"
        nws_cnt = f"{row['niche_watches']}/{row['searches']}"
        share = f"{100.0 * row['niche_watch_share']:.1f}% ({row['niche_watch_s']:.1f}/{row['all_watch_s']:.1f}s)" if row["all_watch_s"] > 0 else "-"
        feed = f"{row['feed_hits']}/{row['feed_total']} {_pct(row['feed_hits'], row['feed_total'])}"
        guard = f"{row['gate_guard_pass']}/{row['gate_guard_total']}"
        lines.append(
            f"{app:9} | {seed:15} | {nwps:9} | {nws_cnt:9} | {share:24} | {feed:13} | {row['vpn_drops']:9} | {guard}"
        )
    return lines


def _format_recorded_table(title: str, recorded_apps: dict[str, dict[str, Any]]) -> list[str]:
    lines = [
        title,
        "app       | searches | step_search | replies | reported_full | reported_partial | reported_watch_s | verified_credit",
        "----------+----------+-------------+---------+---------------+------------------+------------------+----------------",
    ]
    for app, row in recorded_apps.items():
        lines.append(
            f"{app:9} | {row['searches']:8} | {row['step_search_events']:11} | {row['search_replies']:7} | "
            f"{row['reported_full']:13} | {row['reported_partial']:16} | {row['reported_watch_s']:16.2f} | "
            f"{row['verified_credit']:15}"
        )
    return lines


def format_nsf2_report(report: dict[str, Any]) -> str:
    src = report["sources"]
    recorded_report = report.get("recorded", {})
    header = (
        f"nsf2 offline | niche {src['niche']['selected']}/{src['niche']['found_dirs']}"
        f" | main_nichebench {src['main_nichebench']['selected']}/{src['main_nichebench']['found_dirs']}"
        f" | s11 {src['s11']['selected']}/{src['s11']['found_dirs']}"
        f" | legacy(modeled) {src['legacy']['selected']}/{src['legacy']['found_dirs']}"
        f" | recorded(events) {recorded_report.get('total_cases', 0)}"
    )
    lines = [header, f"frozen_niche_sha256: {report['frozen_niche_sha256']}", ""]
    lines.extend(_format_table(f"=== OBSERVED TOTALS ({report['observed']['total_cases']} captures) ===", report["observed"]["apps"]))
    lines.append("")
    hybrid = report.get("hybrid") or {"total_cases": 0, "apps": {}}
    lines.extend(_format_table(f"=== HYBRID TOTALS ({hybrid['total_cases']} s11 modeled-prefix captures) ===", hybrid["apps"]))
    lines.append("")
    lines.extend(_format_table(f"=== MODELED TOTALS ({report['modeled']['total_cases']} legacy scenarios) ===", report["modeled"]["apps"]))
    lines.append("")
    if recorded_report:
        lines.extend(_format_recorded_table(
            f"=== RECORDED EVENTS ({recorded_report.get('total_cases', 0)} live probe runs; raw reports, no verified credit) ===",
            recorded_report.get("apps", {}),
        ))
        lines.append("")
    for name in ("niche", "main_nichebench", "s11", "legacy"):
        kind = "MODELED" if name == "legacy" else ("OBSERVED+HYBRID" if name == "s11" else "OBSERVED")
        lines.extend(_format_table(f"--- source: {name} [{kind}] ({src[name]['selected']} cases) ---", report["by_source"][name]))
        if name == "s11" and isinstance(report.get("s11_provenance"), dict):
            sp = report["s11_provenance"]
            r = sp.get("roles") or {}
            role_bits = " ".join(
                f"{rk}={r[rk]['pass']}/{r[rk]['total']}"
                for rk in ("seed", "guard", "feed", "negative_feed", "health")
                if rk in r
            )
            lines.append(
                f"s11 roles: {role_bits} | empty_dirs={len(sp.get('empty_dirs') or [])} "
                f"| failure_snapshots_reused={sp.get('failure_snapshots_reused', 0)}"
            )
        lines.append("")
    for c in report["cases"]:
        verdict = "PASS" if c["passed"] else "FAIL"
        m = c["metrics"]
        rec = c.get("recorded") or {}
        sim_bit = f"sim nw/s={m['niche_watches_per_search']:.2f} ({m['niche_watches']}/{m['searches']})"
        if m.get("available") is False:
            sim_bit += " [metrics unavailable: no per-item evidence]"
        if rec.get("available"):
            recorded_bit = (
                f"recorded searches={rec.get('searches', 0)} "
                f"reported_full={rec.get('reported_full', 0)} "
                f"reported_partial={rec.get('reported_partial', 0)} "
                f"verified={rec.get('verified_watches', 0)}"
            )
        else:
            recorded_bit = "recorded=n/a"
        lines.append(
            f"{verdict} [{c['source']}:{c['evidence_kind']}] {c['name']} ({c['kind']}) "
            f"{sim_bit} {recorded_bit} "
            f"feed={c['feed_hits']}/{c['feed_total']}: {c['reason']}"
        )
    return "\n".join(lines)

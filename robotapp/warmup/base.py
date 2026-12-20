"""Shared warmup contract, session timer/thermal/VPN guard, and human interaction helpers."""

from __future__ import annotations

import json
import logging
import math
import os
import random
import re
import subprocess
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from ..adb import ABORT_TEMP_C, MAX_TEMP_C, AdbLinkLostError, AdbPhone, Phone
from ..errors import NeedsHuman, NonRecoverableStop, RobotError
from ..fake import FakePhone
from ..health import InRunHealthGuard
from ..human import Humanizer
from ..play_sheet import close_play_sheet
from ..recovery import detect_non_recoverable
from ..recovery_flags import RecoveryFlag, read_recovery_flag, scale_cap
from ..ui import Element, Screen, is_system_nav
from ..window import LockHeld, OutsideWindow, WIB, build_mode, warmup_active_allowed, warmup_seconds_left
from . import brand_files, rules
from .clip_length import LiveClipLengthTracker, find_seekbar_info
from .creators import is_niche as brand_is_niche
from .creators import known_brand, niche_reason, niche_terms
from .learned_creators import DEFAULT_LEARNED_CREATORS_PATH, load_learned_handles, observe_matched_clip
from .niche_core import (
    GAMING_WORDS,
    brand_entry,
    is_off_limits_brand,
    own_keywords,
)
from .plan import (
    G2G_BRAND_ID,
    OFF_LIMITS_BRANDS,
    READ_COMMENTS_S,
    estimate_clip_len_s,
    niche_keywords,
    norm_handle,
    plan_niche_watch_s,
)

log = logging.getLogger("robotapp")

PROTO = 1
PLATFORMS = ("youtube", "tiktok", "instagram")
VTUBERS_BRAND_ID = "a3fbbea9b9fb493bb1473577aa94ad95"
VTUBERS_USER = 11
LIKE_STICK_STATE_PATH = Path(__file__).resolve().parent.parent.parent / "data" / "warmup_like_stick.json"
BRAND_FILES_DIR_ENV = "ROBOTAPP_BRAND_FILES_DIR"
_DEFAULT_BRAND_FILES_DIR = Path(__file__).resolve().parent.parent.parent / "presets" / "brands"


def brand_has_test_brand_cap(
    brand_id: str,
    *,
    brand_files_dir: Path | None = None,
    spec_caps: dict[str, Any] | None = None,
) -> bool:
    """True only for brands with ``caps.test_brand == true``.

    Off-limits brands (GTA 6 Clips) are always rejected. When ``presets/brands/*.json`` is
    not present yet (pre-brand-files checkout), only ``VTUBERS_BRAND_ID`` is allowed unless
    ``spec_caps`` explicitly sets ``test_brand`` to ``False``.
    """
    clean_id = str(brand_id or "").strip()
    if not clean_id or clean_id in OFF_LIMITS_BRANDS:
        return False
    env_dir = os.environ.get(BRAND_FILES_DIR_ENV, "").strip()
    root = brand_files_dir if brand_files_dir is not None else (Path(env_dir) if env_dir else _DEFAULT_BRAND_FILES_DIR)
    brand_file = root / f"{clean_id}.json"
    if brand_file.is_file():
        try:
            body = json.loads(brand_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return False
        caps = body.get("caps") if isinstance(body, dict) else None
        return isinstance(caps, dict) and caps.get("test_brand") is True
    if brand_files_dir is not None or env_dir or (root.is_dir() and any(root.glob("*.json"))):
        return False
    if clean_id != VTUBERS_BRAND_ID:
        return False
    if isinstance(spec_caps, dict) and spec_caps.get("test_brand") is False:
        return False
    return True


def load_liked_hints(profile_id: str, platform: str, path: Path | None = None) -> list[str]:
    """Load persisted liked-video hints for Like-Stick Check across warmup sessions."""
    target = path or LIKE_STICK_STATE_PATH
    try:
        if not target.exists():
            return []
        data = json.loads(target.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return []
        raw = data.get(f"{platform}:{profile_id}") or []
        return [str(x).strip() for x in raw if str(x).strip()]
    except Exception:  # noqa: BLE001
        return []


def record_liked_hint(profile_id: str, platform: str, hint: str, path: Path | None = None) -> None:
    """Persist one liked-video hint (author handle or caption snippet) for next session's Like-Stick Check."""
    clean = " ".join((hint or "").strip().split())[:80]
    if not clean or not profile_id:
        return
    target = path or LIKE_STICK_STATE_PATH
    try:
        data: dict[str, list[str]] = {}
        if target.exists():
            parsed = json.loads(target.read_text(encoding="utf-8"))
            if isinstance(parsed, dict):
                data = {str(k): [str(v) for v in vals] for k, vals in parsed.items() if isinstance(vals, list)}
        key = f"{platform}:{profile_id}"
        items = [x for x in data.get(key, []) if x != clean]
        items.append(clean)
        data[key] = items[-8:]
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(data, indent=1), encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass
FORBIDDEN_PRESS_LABELS = (
    "upload short",
    "create a short",
    "create video",
    "new post",
    "post now",
    "share to",
    "publish",
)
_SOCIAL_APP_PACKAGES: dict[str, tuple[str, ...]] = {
    "tiktok": ("com.zhiliaoapp.musically", "com.ss.android.ugc.trill"),
    "instagram": ("com.instagram.android",),
    "youtube": ("com.google.android.youtube",),
}


class SessionCutoff(RuntimeError):
    """Graceful early exit (window cutoff, thermal pause >= 45 C, or VPN dropped)."""

    def __init__(self, reason_code: str, detail: str = "") -> None:
        self.reason_code = reason_code
        super().__init__(detail or reason_code)


def _is_fatal_stop(exc: BaseException) -> bool:
    """True when an exception is a hard safety/window/lock/link stop that must never be swallowed."""
    return isinstance(
        exc,
        (SessionCutoff, NonRecoverableStop, NeedsHuman, OutsideWindow, LockHeld, AdbLinkLostError),
    )


@dataclass
class WarmupSpec:
    """Warmup job contract passed from ClipMaker to ``robot warmup``."""

    job_id: str
    brand: str
    brand_id: str
    user: int
    proxy_id: str
    profile_id: str
    platform: str
    day_index: int
    targets: dict[str, int]
    account_handle: str = ""
    tiktok_package: str = ""
    search_queries: list[str] = field(default_factory=list)
    anchor_query: str = ""
    off_niche_queries: list[str] = field(default_factory=list)
    niche_keywords: set[str] = field(default_factory=set)
    own_handles: set[str] = field(default_factory=set)
    already_engaged: dict[str, set[str]] = field(default_factory=dict)
    engage_after_s: float = 180.0
    must_finish_by: datetime | None = None
    comment_cmd: list[str] | None = None
    canned_comments: list[str] = field(default_factory=list)
    profile_setup: dict[str, Any] | None = None
    stop_file: Path | None = None
    test_mode: bool = False
    time_zone: str = ""
    gates: list[str] = field(default_factory=list)
    like_stick_path: Path | None = None
    first_post_checks: dict | None = None
    seed_and_steer: bool = False
    # S10: day-plan cap on niche searches (a seed phase or a search steer each count 1). None = no cap (old plans).
    niche_searches: int | None = None
    light: bool = False
    recovery_flag_path: Path | None = None
    search_stream: bool = False
    brand_file: Path | None = None
    bridge_url: str = ""
    query_memory_path: Path | None = None
    watched_memory_path: Path | None = None
    bridge_outbox_path: Path | None = None

    @classmethod
    def from_json(cls, body: dict[str, Any], *, force_test_mode: bool = False) -> "WarmupSpec":
        if body.get("proto") != PROTO:
            raise RobotError(f"unknown warmup protocol version: {body.get('proto')!r}")
        job_id = str(body.get("job_id") or "").strip()
        if not job_id:
            raise RobotError("warmup spec missing job_id")
        platform = str(body.get("platform") or "").strip().lower()
        if platform not in PLATFORMS:
            raise RobotError(f"unsupported warmup platform: {platform!r}")
        profile_id = str(body.get("profile_id") or "").strip()
        if not profile_id:
            raise RobotError("warmup spec missing profile_id")
        if body.get("user") is None:
            raise RobotError("warmup spec missing user (Android space id): refusing to guess")
        user = int(body["user"])
        brand_id = str(body.get("brand_id") or "").strip()
        brand_name = str(body.get("brand") or "").strip()
        if (
            brand_id in OFF_LIMITS_BRANDS
            or is_off_limits_brand(brand_id)
            or is_off_limits_brand(brand_name)
            or brand_files.is_off_limits_ref(brand_id)
            or brand_files.is_off_limits_ref(brand_name)
        ):
            raise RobotError(f"refusing warmup for off-limits brand {brand_id or brand_name!r}")
        brand_file_raw = str(body.get("brand_file") or "").strip()
        brand_file = Path(brand_file_raw) if brand_file_raw else None
        if brand_file is not None:
            if not brand_file.is_file():
                raise RobotError(f"brand_file not found: {brand_file}")
            try:
                brand_files.register_brand_file(brand_file)
            except brand_files.BrandFileError as exc:
                raise RobotError(f"invalid brand_file {brand_file}: {exc}") from exc
        brand_doc = brand_files.find_brand(brand_id) if brand_id else None
        if brand_doc is None and not brand_id:
            brand_doc = brand_files.find_brand(brand_name)
        raw_proxy_id = str(body.get("proxy_id") or "").strip()
        brand_proxy_id = str((brand_doc or {}).get("proxy_id") or "").strip()
        if user == 0 and brand_id != G2G_BRAND_ID and (raw_proxy_id or brand_proxy_id):
            raise RobotError(f"refusing User 0 warmup for brand {brand_id!r} with a proxy configured (home Wi-Fi only)")

        raw_targets = dict(body.get("targets") or {})
        targets = {
            "watch_time_s": max(0, int(raw_targets.get("watch_time_s") or 0)),
            "likes": max(0, int(raw_targets.get("likes") or 0)),
            "saves": max(0, int(raw_targets.get("saves") or 0)),
            "follows": max(0, int(raw_targets.get("follows") or 0)),
            "subscribes": max(0, int(raw_targets.get("subscribes") or 0)),
            "comments": max(0, int(raw_targets.get("comments") or 0)),
            "off_niche": max(0, int(raw_targets.get("off_niche") or 0)),
        }
        day_index = max(1, int(body.get("day_index") or 1))
        test_mode = bool(body.get("test_mode")) or force_test_mode
        if platform == "tiktok" and not test_mode:
            # W2 (2026-12-07): no comments on TikTok days 1-2; max 5 follows a day.
            if day_index <= 2:
                targets["comments"] = 0
            targets["follows"] = min(targets["follows"], 5)
        if platform == "instagram" and not test_mode:
            # Phase 2 guardrail: saves <= floor(likes * 0.35), zero comments on Days 1-2.
            targets["saves"] = min(targets["saves"], math.floor(targets["likes"] * 0.35))
            if day_index <= 2:
                targets["comments"] = 0
        if day_index <= 1 and not test_mode:
            # S2 (2026-12-13): Day-1 write clamps, TT Recipe:85-88 and YT Recipe:370 (TT-WRITE-1, YT-WRITE-1).
            for key, cap in (rules.rule("day1_max").get(platform) or {}).items():
                targets[key] = min(targets.get(key, 0), int(cap))

        queries = [str(q).strip() for q in (body.get("search_queries") or []) if str(q).strip()]
        if not queries and brand_doc is not None:
            queries = list(brand_doc["niche"].get("search_queries") or [])
        persona_kw = [str(k).strip() for k in (body.get("niche_keywords") or []) if str(k).strip()]
        kw = set(own_keywords(persona_kw, queries))
        brand_ref = brand_id if known_brand(brand_id) else brand_name
        entry = brand_entry(brand_ref)
        if entry is not None:
            # S2: the brand's creator list joins the persona words; generic gaming words only for gaming brands.
            if entry.get("gaming"):
                kw |= set(GAMING_WORDS)
            kw = niche_terms(brand_ref, kw)
        own = {norm_handle(str(h)) for h in (body.get("own_handles") or []) if norm_handle(str(h))}
        engaged: dict[str, set[str]] = {}
        for act, items in (body.get("already_engaged") or {}).items():
            engaged[str(act)] = {str(x) for x in (items or []) if str(x)}
        finish = body.get("must_finish_by")
        deadline = datetime.fromisoformat(str(finish).replace("Z", "+00:00")) if finish else None
        if deadline is not None and deadline.tzinfo is None:
            deadline = deadline.replace(tzinfo=WIB)
        engage_after = float(body["engage_after_s"]) if body.get("engage_after_s") is not None else (
            0.0 if test_mode else 180.0
        )
        cmd_raw = body.get("comment_cmd")
        cmd = [str(c) for c in cmd_raw] if isinstance(cmd_raw, list) and cmd_raw else None
        canned = [str(c) for c in (body.get("canned_comments") or []) if str(c).strip()]
        raw_setup = body.get("profile_setup")
        profile_setup = dict(raw_setup) if isinstance(raw_setup, dict) else None
        stop_raw = str(body.get("stop_file") or "").strip()
        stop_file = Path(stop_raw) if stop_raw else None
        raw_tz = str(body.get("time_zone") or "").strip()
        brand_tz = str((brand_doc or {}).get("locale", {}).get("timezone") or "").strip()
        tz = raw_tz or brand_tz or ("Asia/Jakarta" if user == 0 else "America/New_York")
        raw_tt_pkg = str(body.get("tiktok_package") or "").strip()
        brand_tt_pkg = str((brand_doc or {}).get("platforms", {}).get("tiktok", {}).get("package") or "").strip()
        tiktok_package = raw_tt_pkg or brand_tt_pkg
        stamped = bool(str(body.get("plan_version") or "").strip())
        light = bool(body.get("light"))
        niche_searches: int | None = None
        if stamped and raw_targets.get("niche_searches") is not None:
            niche_searches = max(0, int(raw_targets["niche_searches"]))
        elif stamped and light:
            niche_searches = 0  # a stamped light visit is passive: the plan gave no search
        raw_handle = str(body.get("account_handle") or "").strip()
        brand_handle = str(((brand_doc or {}).get("platforms") or {}).get(platform, {}).get("handle") or "").strip()
        return cls(
            job_id=job_id,
            brand=str(body.get("brand") or ""),
            brand_id=brand_id,
            user=user,
            proxy_id=raw_proxy_id or brand_proxy_id,
            profile_id=profile_id,
            platform=platform,
            day_index=day_index,
            targets=targets,
            account_handle=raw_handle or brand_handle,
            tiktok_package=tiktok_package,
            search_queries=queries,
            anchor_query=str(body.get("anchor_query") or "").strip(),
            off_niche_queries=[str(q).strip() for q in (body.get("off_niche_queries") or []) if str(q).strip()],
            niche_keywords=kw,
            own_handles=own,
            already_engaged=engaged,
            engage_after_s=engage_after,
            must_finish_by=deadline,
            comment_cmd=cmd,
            canned_comments=canned,
            profile_setup=profile_setup,
            stop_file=stop_file,
            test_mode=test_mode,
            time_zone=tz,
            gates=[str(g).strip() for g in (body.get("gates") or []) if str(g).strip()],
            like_stick_path=Path(str(body["like_stick_path"])) if body.get("like_stick_path") else None,
            first_post_checks=body["first_post_checks"] if isinstance(body.get("first_post_checks"), dict) else None,
            seed_and_steer=stamped and body.get("seed_and_steer", True) is True,
            niche_searches=niche_searches,
            light=light,
            recovery_flag_path=Path(str(body["recovery_flag_path"])) if body.get("recovery_flag_path") else None,
            search_stream=body.get("search_stream") is True,
            brand_file=brand_file,
            bridge_url=str(body.get("bridge_url") or "").strip().rstrip("/"),
            query_memory_path=Path(str(body["query_memory_path"])) if body.get("query_memory_path") else None,
            watched_memory_path=Path(str(body["watched_memory_path"])) if body.get("watched_memory_path") else None,
            bridge_outbox_path=Path(str(body["bridge_outbox_path"])) if body.get("bridge_outbox_path") else None,
        )


@dataclass
class WarmupResult:
    """Final outcome emitted by ``robot warmup``."""

    profile_id: str
    platform: str
    outcome: str = "done"  # done | partial | failed | needs_human
    watch_s: int = 0
    videos_seen: int = 0
    likes: int = 0
    saves: int = 0
    follows: int = 0
    subscribes: int = 0
    comments: int = 0
    comments_read: int = 0
    comments_liked: int = 0
    searches: int = 0
    off_niche_videos: int = 0
    profile_setup_ok: bool | None = None
    handle: str | None = None
    channel_name: str | None = None
    reason: str | None = None
    reason_code: str | None = None
    battery_temp_c: float | None = None
    like_stick_ok: bool | None = None
    fyp_niche_ratio: float | None = None
    fyp_gate_passed: bool | None = None
    writes: int = 0
    writes_refused: dict[str, int] = field(default_factory=dict)
    watch_stats: dict[str, Any] = field(default_factory=dict)
    feed_niche: dict[str, Any] | None = None
    health: dict[str, Any] | None = None

    @property
    def ok(self) -> bool:
        return self.outcome in ("done", "partial")

    def as_event(self) -> dict[str, Any]:
        return {"t": "warmup_done", **self.__dict__}


def filter_app_elements(elements: list[Element]) -> list[Element]:
    """Exclude SystemUI bars and status notifications from app element matching."""
    out: list[Element] = []
    for e in elements:
        if is_system_nav(e) or (e.resource_id or "").startswith("com.android.systemui:"):
            continue
        low = f"{e.text} {e.desc}".lower()
        if " notification:" in low:
            continue
        out.append(e)
    return out


def is_safe_warmup_target(element: Element) -> bool:
    """True when tapping ``element`` cannot trigger publishing/upload actions."""
    if is_system_nav(element):
        return False
    low = f"{element.text} {element.desc}".strip().lower()
    return not any(bad in low for bad in FORBIDDEN_PRESS_LABELS)


def is_already_liked(element: Element) -> bool:
    """True when a Like control already reflects an active liked state."""
    low = f"{element.desc} {element.text}".strip().lower()
    return bool(element.selected or element.checked or any(w in low for w in ("liked", "unlike", "remove like")))


def comment_appears_in_sheet(elements: list[Element], text: str, height: int = 2400) -> bool:
    """True when a normalized prefix of ``text`` renders above the composer in the open comment sheet."""
    snippet = " ".join((text or "").strip().lower().split())[:24]
    if not snippet:
        return False
    cutoff_y = int(height * 0.80)
    for e in filter_app_elements(elements):
        if e.bounds[1] >= cutoff_y:
            continue
        if e.resource_id.endswith((":id/erj", ":id/layout_comment_thread_edittext_multiline")):
            continue
        txt = " ".join(f"{e.text} {e.desc}".lower().split())
        if txt.startswith(("add comment", "add a comment", "join the conversation")):
            continue
        if snippet in txt:
            return True
    return False


class WarmupSessionDriver:
    """Manages time/thermal/VPN checks, watch slices, events, and comment generation."""

    def __init__(
        self,
        spec: WarmupSpec,
        phone: Phone,
        screen: Screen,
        emit: Callable[[dict], None],
        *,
        ensure_vpn: Callable[[], bool] | None = None,
        vpn_check_interval_s: float = 5.0,
        shots_dir: Path | None = None,
        search_ledger_path: Path | None = None,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        wall_clock: Callable[[], datetime] | None = None,
        rng: random.Random | None = None,
        recovery_flag_path: Path | None = None,
        learned_creators_path: Path | None = None,
        bridge_sink: Any = None,
        query_memory_path: Path | None = None,
        watched_memory_path: Path | None = None,
        bridge_url: str | None = None,
        bridge_token: str = "",
        bridge_outbox_path: Path | None = None,
        search_plan_client: Any = None,
    ) -> None:
        self.spec = spec
        self.phone = phone
        self.screen = screen
        self.bridge_sink = bridge_sink
        if bridge_sink is not None:
            def _wrapped_emit(event: dict) -> None:
                emit(event)
                try:
                    bridge_sink.on_runner_event(event)
                except Exception as exc:  # noqa: BLE001 - bridge telemetry must never break warmup
                    log.debug("bridge sink failed on %s: %s", event.get("t"), exc)

            self.emit = _wrapped_emit
        else:
            self.emit = emit
        self.ensure_vpn = ensure_vpn
        self.vpn_check_interval_s = vpn_check_interval_s
        self.shots_dir = shots_dir
        self.search_ledger_path = search_ledger_path
        self._recovery_flag_path = recovery_flag_path or spec.recovery_flag_path
        self._learned_creators_path: Path | None = (
            learned_creators_path
            if learned_creators_path is not None
            else (DEFAULT_LEARNED_CREATORS_PATH if (isinstance(phone, AdbPhone) and not spec.test_mode) else None)
        )
        self._base_targets = dict(spec.targets)
        self.clock = clock
        self.sleep = sleep
        guard_clock = getattr(getattr(phone, "guard", None), "_clock", None)
        self.wall_clock = wall_clock or guard_clock or (lambda: datetime.now(WIB))
        self.rng = rng or getattr(getattr(screen, "human", None), "rng", None) or random.Random()
        self.human: Humanizer = getattr(screen, "human", None) or Humanizer()
        self.watch_s = 0.0
        self.videos_seen = 0
        self.likes = 0
        self.saves = 0
        self.follows = 0
        self.subscribes = 0
        self.comments = 0
        self.comments_read = 0
        self.comments_liked = 0
        self.searches = 0
        self.niche_searches_started = 0
        self.off_niche_videos = 0
        self.profile_setup_ok: bool | None = None
        self.handle: str | None = None
        self.channel_name: str | None = None
        self.last_battery_temp_c: float | None = None
        self.like_stick_ok: bool | None = None
        self.fyp_niche_ratio: float | None = None
        self.fyp_gate_passed: bool | None = None
        self.engaged: dict[str, set[str]] = {k: set(v) for k, v in spec.already_engaged.items()}
        # S2 (2026-12-13): per-clip watch tracking and the write gate (rules.py).
        self.item: dict[str, Any] | None = None
        self.items_log: list[dict[str, Any]] = []
        self.writes = 0
        self.writes_refused: dict[str, int] = {}
        self._next_ok_at: dict[str, float] = {}
        self._canned_idx = 0
        self._last_battery = self.clock()
        self._last_vpn = self.clock()
        self._last_beat = self.clock()
        # The app this session drives (set by the runner): used to bring it back in front after a VPN restart,
        # and to close Play's "additional files" sheet over TikTok within about 2 s (robotapp/play_sheet.py).
        self.app_package: str = ""
        self._last_play_check = -10.0
        self._play_closed: list[float] = []
        self._last_focus_check = -10.0
        self._focus_recovered: list[float] = []
        self.recovered_focus: bool = False
        self._last_pip_dismiss: dict[str, float] = {}
        self._watch_target_s: float | None = None
        self._active_len_tracker: LiveClipLengthTracker | None = None
        self._learned_handles: set[str] = (
            load_learned_handles(
                self.brand_ref(),
                platform=spec.platform,
                path=self._learned_creators_path,
            )
            if self._learned_creators_path is not None
            else set()
        )
        existing_hg = getattr(phone, "health_guard", None) or getattr(screen, "health_guard", None)
        self.health_guard: InRunHealthGuard = existing_hg or InRunHealthGuard(
            phone,
            target_user=spec.user,
            screen=screen,
            emit=emit,
            clock=self.clock,
            sleep=self.sleep,
        )
        if existing_hg is None and screen is not None and getattr(screen, "health_guard", None) is None:
            self.health_guard.attach_screen(screen)
        self._init_watch_variety_state(
            query_memory_path=query_memory_path,
            watched_memory_path=watched_memory_path,
            bridge_url=bridge_url,
            bridge_token=bridge_token,
            bridge_outbox_path=bridge_outbox_path,
            search_plan_client=search_plan_client,
        )

    def _init_watch_variety_state(
        self,
        *,
        query_memory_path: Path | None,
        watched_memory_path: Path | None,
        bridge_url: str | None,
        bridge_token: str,
        bridge_outbox_path: Path | None,
        search_plan_client: Any,
    ) -> None:
        from ..config import Settings
        from .discoveries import DiscoveryReporter
        from .search_plan import QueryMemory, SearchPlanBridgeClient, SessionSearchPlan
        from .watched_memory import WatchedVideoMemory

        is_adb = isinstance(self.phone, AdbPhone)
        settings = Settings.load() if is_adb else None
        qmem_path = (
            query_memory_path
            if query_memory_path is not None
            else (self.spec.query_memory_path or (settings.query_memory_path if settings is not None else None))
        )
        wmem_path = (
            watched_memory_path
            if watched_memory_path is not None
            else (self.spec.watched_memory_path or (settings.watched_memory_path if settings is not None else None))
        )
        outbox_path = (
            bridge_outbox_path
            if bridge_outbox_path is not None
            else (self.spec.bridge_outbox_path or (settings.bridge_outbox_path if settings is not None else None))
        )
        resolved_url = (
            bridge_url
            if bridge_url is not None
            else (self.spec.bridge_url or (settings.bridge_url if settings is not None else ""))
        )
        resolved_tok = bridge_token or (settings.bridge_token if settings is not None else "")

        if search_plan_client is not None:
            client = search_plan_client
        elif resolved_url or outbox_path is not None:
            client = SearchPlanBridgeClient(
                resolved_url,
                resolved_tok,
                outbox_path=outbox_path,
                clock=self.clock,
            )
        else:
            client = None

        self.search_plan_client = client
        self.query_memory = QueryMemory(qmem_path)
        self.watched_memory = WatchedVideoMemory(wmem_path)
        self.skip_watched_in_feed: bool = True
        self.watch_variety_deep_scroll: bool = True
        self.variety_rng = (
            random.Random()
            if is_adb and not self.spec.test_mode
            else random.Random(f"{self.spec.job_id}|{self.spec.platform}|{self.spec.brand_id}|watch-variety")
        )
        self._allow_brand_file_fallback = is_adb or bool(resolved_url) or (search_plan_client is not None)
        self._spec_queries_snapshot = (self.spec.anchor_query, tuple(self.spec.search_queries))
        self.search_plan = SessionSearchPlan.load(
            brand_id=self.spec.brand_id,
            brand_name=self.spec.brand,
            app=self.spec.platform,
            anchor_query=self.spec.anchor_query,
            search_queries=self.spec.search_queries,
            memory=self.query_memory,
            client=client,
            wall_clock=self.wall_clock,
            allow_brand_file_fallback=self._allow_brand_file_fallback,
        )
        self.discoveries = DiscoveryReporter(
            brand_id=self.spec.brand_id,
            app=self.spec.platform,
            client=client,
            emit=self.emit,
            wall_clock=self.wall_clock,
        )

    def _sync_fallback_search_plan(self) -> None:
        snap = (self.spec.anchor_query, tuple(self.spec.search_queries))
        if snap != self._spec_queries_snapshot:
            self._spec_queries_snapshot = snap
            self.search_plan.refresh_fallback_queries(
                anchor_query=self.spec.anchor_query,
                search_queries=self.spec.search_queries,
                allow_brand_file_fallback=self._allow_brand_file_fallback,
            )

    def planned_queries(self, *, limit: int | None = None) -> list[str]:
        """Return today's ordered queries from the search plan (no repeated side search today)."""
        self._sync_fallback_search_plan()
        return [q.text for q in self.search_plan.ordered_queries(limit=limit)]

    def next_planned_query(self, *, for_re_search: bool = False) -> str | None:
        """Return the next eligible search-plan query for this session, or None."""
        self._sync_fallback_search_plan()
        q = self.search_plan.next_query(for_re_search=for_re_search, advance=for_re_search)
        return q.text if q is not None else None

    def is_own_handle(self, handle: str) -> bool:
        """True when ``handle`` matches any of our brand/account/live handles (NFKC-normalized)."""
        from .plan import is_own_account

        own = set(self.spec.own_handles or ())
        if self.spec.account_handle:
            own.add(self.spec.account_handle)
        if self.handle:
            own.add(self.handle)
        return is_own_account(handle, own)

    def watched_brand_key(self) -> str:
        """Stable non-empty brand key for 5-day watched-video memory."""
        return (self.spec.brand_id or "").strip() or (self.spec.brand or "").strip()

    def has_watched_video(
        self,
        *,
        video_id: str = "",
        creator: str = "",
        title: str = "",
        card_label: str = "",
    ) -> bool:
        """True when this video was already watched for this brand/app within the last 5 days."""
        return self.watched_memory.has_watched(
            self.watched_brand_key(),
            self.spec.platform,
            video_id=video_id,
            creator=creator,
            title=title,
            card_label=card_label,
            now=self.wall_clock(),
        )

    def record_watched_video(
        self,
        *,
        video_id: str = "",
        creator: str = "",
        title: str = "",
        card_label: str = "",
    ) -> None:
        """Record a watched video in the 5-day per-brand watched-video memory."""
        self.watched_memory.record_watched(
            self.watched_brand_key(),
            self.spec.platform,
            video_id=video_id,
            creator=creator,
            title=title,
            card_label=card_label,
            now=self.wall_clock(),
        )

    def report_niche_video_discoveries(
        self,
        *,
        creator: str = "",
        title_or_caption: str = "",
        search_topic: str = "",
    ) -> int:
        """Report close-to-niche discoveries from a niche-verified video (never acted on unvetted)."""
        from .discoveries import extract_niche_video_discoveries

        own = set(self.spec.own_handles)
        if self.spec.account_handle:
            own.add(self.spec.account_handle)
        if self.handle:
            own.add(self.handle)
        cands = extract_niche_video_discoveries(
            self.spec.platform,
            creator=creator,
            title_or_caption=title_or_caption,
            search_topic=search_topic,
            own_handles=own,
        )
        return self.discoveries.report(cands, query_id=self.search_plan.active_query_id)

    def report_screen_discoveries(
        self,
        elements: list[Element],
        *,
        current_query: str = "",
        current_handle: str = "",
    ) -> int:
        """Read IG 'Suggested for you' or TT/YT 'Others searched for' from an already-read niche screen."""
        from .discoveries import extract_ig_suggested_accounts, extract_others_searched

        size = self.screen.size() if hasattr(self.screen, "size") else (1080, 2400)
        own = set(self.spec.own_handles)
        if self.spec.account_handle:
            own.add(self.spec.account_handle)
        if self.handle:
            own.add(self.handle)
        cands = []
        if self.spec.platform == "instagram" and current_handle:
            cands.extend(
                extract_ig_suggested_accounts(
                    elements,
                    own_handles=own,
                    current_handle=current_handle,
                    screen_size=size,
                )
            )
        if current_query:
            cands.extend(
                extract_others_searched(
                    elements,
                    platform=self.spec.platform,
                    current_query=current_query,
                    screen_size=size,
                )
            )
        return self.discoveries.report(cands, query_id=self.search_plan.active_query_id)

    def recovery_flag(self) -> RecoveryFlag:
        return read_recovery_flag(self.spec.profile_id, path=self._recovery_flag_path)

    def recovery_needs_human(self) -> str | None:
        return self.recovery_flag().needs_human

    def recovery_writes_blocked(self) -> bool:
        return self.recovery_flag().writes_blocked(self.wall_clock())

    def recovery_cap_factor(self) -> float:
        return self.recovery_flag().factor(self.wall_clock())

    def effective_target(self, key: str) -> int:
        base_val = max(0, int(self._base_targets.get(key, self.spec.targets.get(key, 0)) or 0))
        if key not in ("likes", "saves", "follows", "subscribes", "comments"):
            return base_val
        flag = self.recovery_flag()
        now_dt = self.wall_clock()
        if flag.writes_blocked(now_dt):
            return 0
        return scale_cap(base_val, flag.factor(now_dt))

    def remaining(self, key: str) -> int:
        done_map = {
            "likes": self.likes,
            "saves": self.saves,
            "follows": self.follows,
            "subscribes": self.subscribes,
            "comments": self.comments,
        }
        return max(0, self.effective_target(key) - done_map.get(key, 0))

    def has_engaged(self, action_type: str, target_id: str) -> bool:
        return bool(target_id) and target_id in self.engaged.get(action_type, ())

    # --- Niche match (step 4) -------------------------------------------------------------------------------
    def is_vtubers_test_brand(self) -> bool:
        """True only for verified vtubers User 11 build probes (no session write-cap clamp)."""
        if self.spec.brand_id != VTUBERS_BRAND_ID or self.spec.user != VTUBERS_USER:
            return False
        if not brand_files.is_uncapped_test_brand(self.spec.brand_id):
            # Fallback if brand file is absent: vtubers on User 11 stays recognized for one release.
            if brand_files.find_brand(self.spec.brand_id) is not None:
                return False
        from .seed_steer import _vtubers_build_probe_exempt

        exempt, _ = _vtubers_build_probe_exempt(self.phone, self.spec.platform)
        return bool(exempt)

    def _is_uncapped_brand_session(self) -> bool:
        """True when session write cap is lifted (verified vtubers probe or a non-vtubers uncapped test brand file)."""
        if self.is_vtubers_test_brand():
            return True
        if not self.spec.brand_id or self.spec.brand_id == VTUBERS_BRAND_ID:
            return False
        doc = brand_files.find_brand(self.spec.brand_id)
        if doc is None:
            return False
        caps = doc.get("caps") or {}
        if not (caps.get("test_brand") and caps.get("uncapped")):
            return False
        dev_user = (doc.get("device") or {}).get("phone_space_user")
        return dev_user is not None and int(dev_user) == int(self.spec.user)

    def brand_ref(self) -> str:
        return self.spec.brand_id if known_brand(self.spec.brand_id) else (self.spec.brand or self.spec.brand_id)

    def is_niche_text(self, text: str, *, creator: str = "", ocr_text: str = "") -> bool:
        """Brand creator list + persona keywords + learned creators (``creators.is_niche``)."""
        return brand_is_niche(
            text,
            self.brand_ref(),
            self.spec.niche_keywords,
            creator_handle=creator,
            learned_handles=self._learned_handles,
            ocr_text=ocr_text,
        )

    def observe_niche_clip(
        self,
        *,
        creator: str,
        caption: str,
        niche_text: str,
        clip_id: str = "",
        ocr_text: str = "",
    ) -> bool:
        """Record a statically matched clip so repeat creators promote after 3+ distinct clips."""
        if self._learned_creators_path is None:
            return False
        clean_creator = norm_handle(creator)
        if not clean_creator:
            return False
        static_reason = niche_reason(
            niche_text,
            self.brand_ref(),
            self.spec.niche_keywords,
            creator_handle=creator,
            ocr_text=ocr_text,
        )
        if not static_reason:
            return False
        cid = clip_id or f"{self.spec.platform}:{clean_creator}:{' '.join((caption or '').lower().split())[:80]}"
        own = set(self.spec.own_handles)
        if self.spec.account_handle:
            own.add(norm_handle(self.spec.account_handle))
        promoted = observe_matched_clip(
            self.brand_ref(),
            self.spec.platform,
            clean_creator,
            cid,
            caption=caption,
            own_handles=own,
            source=static_reason,
            path=self._learned_creators_path,
        )
        if promoted:
            self._learned_handles = load_learned_handles(
                self.brand_ref(),
                platform=self.spec.platform,
                path=self._learned_creators_path,
            )
        return promoted

    def clip_kind(
        self,
        text: str,
        *,
        off_owed: int = 0,
        creator: str = "",
        ocr_text: str = "",
        image_reason: str = "",
    ) -> str:
        """``niche`` | ``owed`` | ``off`` | ``unknown`` for one clip's caption + creator text."""
        if (image_reason or "").strip():
            return "niche"
        if not (text or "").strip() and not (creator or "").strip() and not (ocr_text or "").strip():
            return "unknown"
        if self.is_niche_text(text, creator=creator, ocr_text=ocr_text):
            return "niche"
        if not self.spec.niche_keywords and not known_brand(self.brand_ref()):
            return "unknown"
        return "owed" if off_owed > 0 else "off"

    # --- Per-clip watch tracking (step 5) ---------------------------------------------------------------------
    def begin_item(
        self,
        kind: str = "unknown",
        *,
        est_len_s: float | None = None,
        len_src: str = "",
        mode: str = "",
        long_form: bool = False,
        texts: list[str] | None = None,
        image_reason: str = "",
    ) -> dict[str, Any]:
        """Close the open clip (if any) and open a new one. Watch seconds then add to it."""
        self.end_item()
        ui_len_s = est_len_s if len_src == "ui" else None
        if self.spec.test_mode:
            # Test-mode watches are 4-11 s: judge them against a test-sized clip, or the gate blocks every write.
            est_len_s, len_src = float(rules.rule("test_mode_len_s")), "test"
        elif est_len_s is None:
            if long_form:
                est_len_s, len_src = float(rules.rule("typical_long_len_s")), "typical"
            else:
                est_len_s, len_src = estimate_clip_len_s(texts, self.spec.platform, test_mode=self.spec.test_mode)
        self.item = {
            "kind": kind,
            "mode": mode,
            "est_len_s": round(float(est_len_s), 1),
            "len_src": len_src or "given",
            "long_form": long_form,
            "watched_s": 0.0,
        }
        if ui_len_s:
            self.item["ui_len_s"] = round(float(ui_len_s), 1)
        clean_img_reason = (image_reason or "").strip()
        if clean_img_reason:
            self.item["image_reason"] = clean_img_reason
        return self.item

    def end_item(self) -> None:
        """Close the open clip: log its watched % (``watch_item`` event) and keep it for the session stats."""
        item = self.item
        self.item = None
        if not item or item["watched_s"] <= 0:
            return
        pct = item["watched_s"] / max(1.0, item["est_len_s"])
        rec = {k: v for k, v in item.items() if k != "max_watch_s"}
        rec["pct"] = round(pct, 3)
        self.items_log.append(rec)
        self.emit({"t": "watch_item", "job": self.spec.job_id, "platform": self.spec.platform, **rec,
                   "watched_s": round(item["watched_s"], 1)})

    def item_pct(self) -> float:
        item = self.item
        if not item:
            return 0.0
        return item["watched_s"] / max(1.0, item["est_len_s"])

    def effective_item_pct(self) -> float:
        """Watched fraction capped by per-clip short-form `max_watch_s` (never by a truncated session `limit_s`)."""
        item = self.item
        if not item:
            return 0.0
        est_len = max(1.0, float(item["est_len_s"]))
        cap = item.get("max_watch_s")
        if not self.spec.test_mode and cap is not None and float(cap) >= 60.0 and est_len > float(cap):
            est_len = float(cap)
        return float(item["watched_s"]) / est_len

    def _watched_items(self) -> list[dict[str, Any]]:
        logs = list(self.items_log)
        if self.item and self.item["watched_s"] > 0:
            logs.append({**self.item, "pct": self.item_pct()})
        return logs

    def niche_watch_share(self) -> float:
        """Share of tracked watch time spent on niche items, including the current item."""
        logs = self._watched_items()
        total = sum(item["watched_s"] for item in logs)
        niche = sum(item["watched_s"] for item in logs if item["kind"] == "niche")
        return niche / total if total > 0 else 0.0

    def watch_stats(self) -> dict[str, Any]:
        """Session summary of the per-clip log (estimates: native apps show no progress bar)."""
        logs = self._watched_items()
        niche = [r for r in logs if r["kind"] == "niche"]
        off = [r for r in logs if r["kind"] == "off"]
        skips = [r for r in off if r.get("mode") == "quick_skip"]
        niche_watch_s = sum(r["watched_s"] for r in niche)
        total_watch_s = sum(r["watched_s"] for r in logs)
        return {
            "items": len(logs),
            "niche": len(niche),
            "niche_full": sum(1 for r in niche if r["pct"] >= 1.0),
            "rewatch": sum(1 for r in niche if r.get("mode") == "rewatch"),
            "off": len(off),
            "off_quick_skips": len(skips),
            "off_skip_rate": round(len(skips) / len(off), 3) if off else None,
            "owed": sum(1 for r in logs if r["kind"] == "owed"),
            "unknown": sum(1 for r in logs if r["kind"] == "unknown"),
            "avg_pct": round(sum(r["pct"] for r in logs) / len(logs), 3) if logs else None,
            "len_from_ui": sum(1 for r in logs if r.get("len_src") == "ui"),
            "niche_watch_s": round(niche_watch_s, 3),
            "total_watch_s": round(total_watch_s, 3),
            "niche_watch_share": round(niche_watch_s / total_watch_s, 4) if total_watch_s > 0 else None,
        }

    # --- Write gate and caps (steps 6-7) ---------------------------------------------------------------------
    _GAP_KEY = {"like": "like", "comment_like": "like", "follow": "follow", "subscribe": "follow", "comment": "comment"}

    def _gap_s(self, key: str) -> float:
        if self.spec.test_mode:
            return 0.0
        lo, hi = rules.per_platform("gap_s", self.spec.platform)[key]
        return self.rng.uniform(lo, hi)

    def _refuse(self, action: str, why: str) -> bool:
        self.writes_refused[why] = self.writes_refused.get(why, 0) + 1
        log.debug("warmup: %s refused (%s)", action, why)
        return False

    def niche_search_left(self) -> bool:
        """True while the day plan still allows a niche search (always true when the plan sets no cap)."""
        cap = self.spec.niche_searches
        return cap is None or self.niche_searches_started < cap

    def take_niche_search(self) -> bool:
        """Count one niche search (seed phase or search steer). False, and nothing counted, when the plan cap is used."""
        if not self.niche_search_left():
            log.info("warmup: niche search skipped, the day plan allows %s", self.spec.niche_searches)
            return False
        self.niche_searches_started += 1
        return True

    def release_niche_search(self) -> None:
        """Refund a niche search slot when a budget/cooldown guard prevented any search from running."""
        if self.niche_searches_started > 0:
            self.niche_searches_started -= 1

    def can_write(self, action: str) -> bool:
        """True when one more ``action`` (like | save | follow | subscribe | comment | comment_like) is allowed now.

        Checks: session cap of 15 writes, 1 comment per session, saves <= floor(likes done * 0.35), the
        watched-% gate on the current clip (IG 70%, TT 80%, YT 75%; long-form: 3 min also passes), the
        per-type gaps (in watch seconds), and no comment hearts on a day with zero write targets.
        Applies in test mode too, except the gaps.
        """
        flag = self.recovery_flag()
        now_dt = self.wall_clock()
        if flag.needs_human:
            return self._refuse(action, "recovery_needs_human")
        if flag.writes_blocked(now_dt):
            return self._refuse(action, "recovery_blocked")
        factor = flag.factor(now_dt)
        uncapped_ok = factor > 0.0 and self._is_uncapped_brand_session()
        bcaps = brand_files.brand_caps(self.spec.brand_id) if self.spec.brand_id else {}
        base_writes = bcaps.get("max_writes_per_session") or int(rules.rule("max_writes_per_session"))
        max_writes = scale_cap(int(base_writes), factor)
        if self.writes >= max_writes and not uncapped_ok:
            return self._refuse(action, "session_cap")
        base_comments = (
            bcaps["max_comments_per_session"]
            if bcaps.get("max_comments_per_session") is not None
            else int(rules.rule("max_comments_per_session"))
        )
        max_comments = scale_cap(int(base_comments), factor)
        if action == "comment" and self.comments >= max_comments and not uncapped_ok:
            return self._refuse(action, "comment_cap")
        if action == "save" and self.saves + 1 > math.floor(self.likes * float(rules.rule("save_like_ratio"))):
            return self._refuse(action, "save_ratio")
        if action == "comment_like":
            if not any(self.effective_target(k) > 0 for k in ("likes", "saves", "follows", "subscribes", "comments")):
                return self._refuse(action, "zero_write_day")
        item = self.item
        need = float(rules.per_platform("min_watch_pct_before_write", self.spec.platform))
        if item is None or item.get("mode") == "quick_skip":
            return self._refuse(action, "watch_pct")
        if item.get("kind") != "niche":
            return self._refuse(action, "non_niche")
        if self.effective_item_pct() < need:
            floor_s = float(rules.rule("long_form_min_watch_s_before_write"))
            if not (item.get("long_form") and not self.spec.test_mode and item["watched_s"] >= floor_s):
                return self._refuse(action, "watch_pct")
        now = self.watch_s
        gap_key = self._GAP_KEY.get(action)
        if gap_key and now < self._next_ok_at.get(gap_key, 0.0):
            return self._refuse(action, f"gap_{gap_key}")
        if now < self._next_ok_at.get("any", 0.0):
            return self._refuse(action, "gap_comment")
        return True

    def note_write(self, action: str) -> None:
        """Count one real write and start its gap clock."""
        self.writes += 1
        now = self.watch_s
        gap_key = self._GAP_KEY.get(action)
        if gap_key:
            self._next_ok_at[gap_key] = now + self._gap_s(gap_key)
        if action == "comment":
            # Recipe:311 "60-120 s around comments": no write of any kind right after a comment.
            self._next_ok_at["any"] = now + self._gap_s("comment")

    def try_comment_like(self) -> bool:
        """Gate + roll for one comment heart while reading comments (it is a write: YT-WRITE-4)."""
        if not self.can_write("comment_like"):
            return False
        return self.spec.test_mode or self.rng.random() < float(rules.rule("comment_heart_chance"))

    def note_comment_like(self) -> None:
        self.comments_liked += 1
        self.note_write("comment_like")

    def check_environment(self, elements: list[Element] | None = None) -> None:
        """Check stop request, recovery pause, window cutoff, battery/heat limits, Guard 0 checkpoints, and VPN."""
        if (nh := self.recovery_needs_human()):
            raise SessionCutoff("needs_human", nh)
        if self.spec.stop_file is not None and self.spec.stop_file.exists():
            raise SessionCutoff("stopped", "stop requested by caller")
        now_dt = self.wall_clock()
        if not warmup_active_allowed(now_dt) and not build_mode():
            raise SessionCutoff("window_cutoff", f"past 04:55 WIB cutoff ({now_dt:%H:%M})")
        if self.spec.must_finish_by and now_dt >= self.spec.must_finish_by:
            raise SessionCutoff("window_cutoff", "warmup deadline reached")

        now_mono = self.clock()
        bat = None
        if elements is not None or now_mono - self._last_battery >= 15.0:
            self._last_battery = now_mono
            try:
                bat = self.phone.battery()
            except Exception as exc:  # noqa: BLE001
                if _is_fatal_stop(exc):
                    raise
                bat = None
            if bat is not None:
                self.last_battery_temp_c = float(bat.temperature_c)
                if bat.temperature_c >= ABORT_TEMP_C:
                    raise NonRecoverableStop(
                        f"phone at {bat.temperature_c:.1f} C (abort >= {ABORT_TEMP_C:g} C)",
                        scope="phone",
                        kind="heat",
                    )
                if bat.temperature_c >= MAX_TEMP_C:
                    raise SessionCutoff("thermal_pause", f"battery at {bat.temperature_c:.1f} C (>= {MAX_TEMP_C:g} C)")
                if bat.level < 25:
                    raise NonRecoverableStop(f"battery low ({bat.level} %)", scope="phone", kind="battery")
            if elements is not None:
                found = detect_non_recoverable(self.phone, elements, self.spec.platform, min_battery=25)
                if found is not None:
                    scope, kind, why = found
                    raise NonRecoverableStop(why, scope=scope, kind=kind)

        if self.health_guard is not None:
            self.health_guard.check_periodic(battery=bat, allow_heal=True)

        if (self.spec.user != 0 and self.ensure_vpn is not None
                and now_mono - self._last_vpn >= self.vpn_check_interval_s):
            self._check_vpn()

        self._close_play_sheet(elements)
        self.recovered_focus = self._recover_focus_and_os_overlays(elements)
        self._dismiss_foreign_pip(elements)

        if now_mono - self._last_beat >= 30.0:
            self._last_beat = now_mono
            self.emit(
                {
                    "t": "step",
                    "job": self.spec.job_id,
                    "name": "watching",
                    "watch_s": int(round(self.watch_s)),
                    "videos_seen": self.videos_seen,
                    "temperature_c": self.last_battery_temp_c,
                }
            )

    PLAY_SHEET_LOOP = 5  # this many closes within PLAY_SHEET_WINDOW_S: the sheet keeps coming back, stop clearly
    PLAY_SHEET_WINDOW_S = 90.0

    def _close_play_sheet(self, elements: list[Element] | None) -> None:
        """TikTok only: close Play's "additional files" sheet at once (Dismiss/Back, never Download).

        The words in the tree are checked on every call (free); the foreground package is read at most every 2 s.
        """
        if self.spec.platform != "tiktok" or not self.app_package:
            return
        now = self.clock()
        check_pkg = now - self._last_play_check >= 2.0
        if check_pkg:
            self._last_play_check = now
        if not close_play_sheet(
            self.phone, self.screen, elements, package=self.app_package, user=self.spec.user,
            check_package=check_pkg, sleep=self.sleep,
        ):
            return
        if hasattr(self.screen, "elements"):
            self.screen.elements()
        self._play_closed = [t for t in self._play_closed if now - t < self.PLAY_SHEET_WINDOW_S] + [now]
        self.emit({"t": "info", "name": "play sheet closed", "count": len(self._play_closed)})
        if len(self._play_closed) >= self.PLAY_SHEET_LOOP:
            raise SessionCutoff(
                "play_sheet_loop",
                f"Play's 'additional files' sheet closed {len(self._play_closed)} times in {self.PLAY_SHEET_WINDOW_S:.0f} s; "
                "the installed TikTok is missing a dynamic module (install the bundle variant)",
            )

    _FOCUS_RECOVERY_MAX = 4
    _FOCUS_RECOVERY_WINDOW_S = 120.0
    _HIJACK_CAPTION_ID_SUFFIXES = (
        ":id/caption",
        ":id/clips_caption_text",
        ":id/clips_caption_text_view",
        ":id/caption_text_view",
        ":id/desc",
        ":id/title",
        ":id/video_title",
        ":id/description",
    )

    @staticmethod
    def _detect_focus_hijack(platform: str, elements: list[Element]) -> str | None:
        """Detect OS USB chooser, YouTube Shorts PiP, SFA foreground, GMS Help, or launcher hijack from UI elements."""
        if not elements:
            return None
        own_pkgs = _SOCIAL_APP_PACKAGES.get(platform, ())
        has_own_app_id = any(
            (rid := e.resource_id or "") and any(rid.startswith(f"{pkg}:") for pkg in own_pkgs)
            for e in elements
        )
        has_os_dialog_id = any(
            (rid := e.resource_id or "").startswith(
                ("com.android.settings:", "com.android.systemui:", "com.transsion.", "android:id/")
            )
            and rid not in (
                "android:id/content",
                "android:id/statusBarBackground",
                "android:id/navigationBarBackground",
            )
            for e in elements
        )
        has_sfa_id = any((e.resource_id or "").startswith("io.nekohasekai.sfa:") for e in elements)
        non_caption_labels = [
            f"{e.text} {e.desc}".strip().lower()
            for e in elements
            if (e.text or e.desc)
            and (rid := e.resource_id or "") != "vision:ocr"
            and not rid.startswith("vision:ocr:")
            and not (
                rid.endswith(WarmupSessionDriver._HIJACK_CAPTION_ID_SUFFIXES)
                and any(rid.startswith(f"{pkg}:") for pkg in own_pkgs)
            )
        ]
        if (has_os_dialog_id or not has_own_app_id) and any(
            phrase in label
            for label in non_caption_labels
            for phrase in (
                "your phone is charging",
                "before enabling pc connection",
                "use usb for",
                "usb preferences",
            )
        ):
            return "usb_chooser"
        if platform == "youtube":
            reel_boxes = [
                e for e in elements
                if e.area > 0 and e.resource_id.endswith((":id/reel_recycler", ":id/reel_player_page_container"))
            ]
            if reel_boxes and all(e.bounds[0] >= 250 and (e.bounds[2] - e.bounds[0]) <= 520 for e in reel_boxes):
                return "youtube_pip"
        if (has_sfa_id or not has_own_app_id) and any("goroutines" in label for label in non_caption_labels) and any(
            key in label for label in non_caption_labels for key in ("dashboard", "upload", "download")
        ):
            return "sfa_foreground"
        if any(
            e.resource_id.endswith((":id/folder_icon_name", ":id/ts_btn_recents_clear", ":id/recent_overview_panel"))
            or e.resource_id.startswith(("com.transsion.XOSLauncher:", "com.android.launcher"))
            or "folder: xos family" in (e.desc or "").lower()
            for e in elements
        ):
            return "launcher_foreground"
        if any(
            (e.resource_id or "").startswith("com.google.android.gms:id/gh_")
            for e in elements
        ):
            return "gms_help_overlay"
        if not has_own_app_id:
            all_rids = [(e.resource_id or "").lower() for e in elements if e.resource_id]
            if any(
                marker in rid
                for rid in all_rids
                for marker in (
                    "keyguard_pin",
                    "keyguard_password",
                    "keyguard_pattern",
                    "bouncer",
                    "passwordentry",
                    "pinentry",
                )
            ):
                return "screen_locked_secure"
            sysui_rids = [rid for rid in all_rids if rid.startswith("com.android.systemui:")]
            if any(
                rid.startswith(
                    (
                        "com.android.systemui:id/faceunlock_view",
                        "com.android.systemui:id/keyguard_",
                        "com.android.systemui:id/lock_icon",
                    )
                )
                for rid in sysui_rids
            ):
                return "screen_locked"
            if (
                "com.android.systemui:id/scrim_behind" in sysui_rids
                and "com.android.systemui:id/notification_panel" in sysui_rids
            ):
                return "notification_shade"
        return None

    def _recover_focus_and_os_overlays(self, elements: list[Element] | None) -> bool:
        """Self-heal repeatable OS USB dialogs, YouTube PiP, GMS Help, and SFA/launcher focus loss across all platforms."""
        if not self.app_package:
            return False
        now = self.clock()
        trigger: str | None = None
        if elements:
            trigger = self._detect_focus_hijack(self.spec.platform, elements)
        elif isinstance(self.phone, AdbPhone) and (
            elements is not None or now - self._last_focus_check >= 8.0
        ):
            self._last_focus_check = now
            try:
                if hasattr(self.phone, "focused_window"):
                    try:
                        focus = self.phone.focused_window(timeout=5.0) or ""
                    except TypeError:
                        focus = self.phone.focused_window() or ""
                else:
                    focus = self.phone.shell("dumpsys window | grep -E 'mCurrentFocus|mFocusedWindow'", timeout=3.0)
            except Exception as exc:  # noqa: BLE001
                if _is_fatal_stop(exc):
                    raise
                focus = ""
            focus_low = (focus or "").lower()
            if any(tok in focus_low for tok in ("bouncer", "keyguardpin", "keyguardpassword", "keyguardpattern")):
                trigger = "screen_locked_secure"
            elif any(tok in focus_low for tok in ("keyguard", "lockscreen")):
                trigger = "screen_locked"
            elif "notificationshade" in focus_low:
                policy_low = ""
                if hasattr(self.phone, "shell"):
                    try:
                        policy_low = (self.phone.shell("dumpsys window policy", timeout=3.0) or "").lower()
                    except Exception as exc:  # noqa: BLE001
                        if _is_fatal_stop(exc):
                            raise
                        policy_low = ""
                keyguard_up = any(
                    tok in policy_low
                    for tok in (
                        "isstatusbarkeyguard=true",
                        "iskeyguardshowing=true",
                        "mshowinglockscreen=true",
                        "mdreaminglockscreen=true",
                    )
                )
                if "isstatusbarkeyguard=false" in policy_low and not keyguard_up:
                    trigger = "notification_shade"
                else:
                    trigger = "screen_locked"
            else:
                m = re.search(r"\bu(\d+)\s+([\w.]+)/([\w.$]+)", focus or "")
                if m and int(m[1]) == self.spec.user and m[2] != self.app_package:
                    pkg_low = m[2].lower()
                    act_low = m[3].lower()
                    if pkg_low == "com.android.settings" and "usb" in act_low:
                        trigger = "usb_chooser"
                    elif pkg_low == "io.nekohasekai.sfa":
                        trigger = "sfa_foreground"
                    elif pkg_low == "com.google.android.gms" and "help" in act_low:
                        trigger = "gms_help_overlay"
                    elif "launcher" in pkg_low:
                        trigger = "launcher_foreground"
        if not trigger:
            return False
        if trigger == "screen_locked_secure":
            raise NonRecoverableStop(
                "screen locked with PIN/pattern/bouncer",
                scope="phone",
                kind="needs_human",
            )
        if trigger == "screen_locked" and self.spec.user == 0:
            raise NonRecoverableStop(
                "refusing automatic lockscreen unlock on User 0",
                scope="phone",
                kind="needs_human",
            )
        self._focus_recovered = [t for t in self._focus_recovered if now - t < self._FOCUS_RECOVERY_WINDOW_S]
        if len(self._focus_recovered) >= self._FOCUS_RECOVERY_MAX:
            return False
        self._focus_recovered.append(now)

        if trigger in ("usb_chooser", "gms_help_overlay") and hasattr(self.screen, "press_back"):
            try:
                self.screen.press_back()
                self.sleep(1.0 if trigger == "gms_help_overlay" else 0.8)
            except Exception as exc:  # noqa: BLE001
                if _is_fatal_stop(exc):
                    raise

        from ..vpn import start_recovery_app

        if trigger == "gms_help_overlay":
            if hasattr(self.screen, "elements"):
                try:
                    after_els = self.screen.elements()
                except Exception as exc:  # noqa: BLE001
                    if _is_fatal_stop(exc):
                        raise
                    after_els = []
                if any((e.resource_id or "").startswith("com.google.android.gms:id/gh_") for e in after_els):
                    if hasattr(self.screen, "press_back"):
                        try:
                            self.screen.press_back()
                            self.sleep(1.0)
                        except Exception as exc:  # noqa: BLE001
                            if _is_fatal_stop(exc):
                                raise
                    try:
                        after_second = self.screen.elements()
                    except Exception as exc:  # noqa: BLE001
                        if _is_fatal_stop(exc):
                            raise
                        after_second = []
                    if any((e.resource_id or "").startswith("com.google.android.gms:id/gh_") for e in after_second):
                        return False
        elif trigger == "notification_shade":
            win_rem = self._remaining_window_s()
            if win_rem is not None and win_rem <= 0.0:
                raise SessionCutoff("window_cutoff", "warmup deadline or window cutoff reached during shade collapse")
            base_cap = 2.0 if isinstance(self.phone, AdbPhone) else 0.6
            collapse_timeout = min(base_cap, win_rem) if win_rem is not None else base_cap
            if hasattr(self.phone, "shell"):
                try:
                    self.phone.shell("cmd statusbar collapse", timeout=collapse_timeout)
                except Exception as exc:  # noqa: BLE001
                    if _is_fatal_stop(exc):
                        raise
            win_rem_after = self._remaining_window_s()
            if win_rem_after is not None and win_rem_after <= 0.0:
                raise SessionCutoff("window_cutoff", "warmup deadline or window cutoff reached after shade collapse")
            resume_budget = min(6.0, win_rem_after) if win_rem_after is not None else 6.0
            if not self._resume_app_after_vpn(self.clock() + resume_budget):
                return False
        elif trigger == "screen_locked":
            win_rem = self._remaining_window_s()
            if win_rem is not None and win_rem <= 0.0:
                raise SessionCutoff("window_cutoff", "warmup deadline or window cutoff reached while screen locked")
            wake_budget = min(15.0, win_rem) if win_rem is not None else 15.0
            wake_deadline = self.clock() + wake_budget
            from ..spaces import _keyguard_showing, wake_screen_stealth

            try:
                try:
                    wake_screen_stealth(
                        self.phone,
                        user_id=self.spec.user,
                        sleep=self.sleep,
                        deadline=wake_deadline,
                        clock=self.clock,
                    )
                except TypeError:
                    wake_screen_stealth(self.phone, user_id=self.spec.user, sleep=self.sleep)
            except Exception as exc:  # noqa: BLE001
                if _is_fatal_stop(exc):
                    raise
            if isinstance(self.phone, AdbPhone):
                win_rem_kg = self._remaining_window_s()
                if win_rem_kg is not None and win_rem_kg <= 0.0:
                    raise SessionCutoff("window_cutoff", "warmup deadline or window cutoff reached before keyguard recheck")
                kg_timeout = min(10.0, win_rem_kg) if win_rem_kg is not None else 10.0
                try:
                    try:
                        still_locked = _keyguard_showing(self.phone, timeout=kg_timeout)
                    except TypeError:
                        still_locked = _keyguard_showing(self.phone)
                except Exception as exc:  # noqa: BLE001
                    if _is_fatal_stop(exc):
                        raise
                    still_locked = True
                if still_locked:
                    raise NonRecoverableStop(
                        "screen stayed locked after wake",
                        scope="phone",
                        kind="needs_human",
                    )
            win_rem_after = self._remaining_window_s()
            if win_rem_after is not None and win_rem_after <= 0.0:
                raise SessionCutoff("window_cutoff", "warmup deadline or window cutoff reached after wake")
            sleep_s = min(1.0, win_rem_after) if win_rem_after is not None else 1.0
            if sleep_s > 0.0:
                self.sleep(sleep_s)
            win_rem_resume = self._remaining_window_s()
            if win_rem_resume is not None and win_rem_resume <= 0.0:
                raise SessionCutoff("window_cutoff", "warmup deadline or window cutoff reached before app resume")
            resume_budget = min(6.0, win_rem_resume) if win_rem_resume is not None else 6.0
            if not self._resume_app_after_vpn(self.clock() + resume_budget):
                return False
        elif trigger in ("youtube_pip", "usb_chooser"):
            try:
                start_recovery_app(self.phone, self.app_package, self.spec.user, 2.0)
                self.sleep(1.0)
            except Exception as exc:  # noqa: BLE001
                if _is_fatal_stop(exc):
                    raise
        else:
            if not self._resume_app_after_vpn(self.clock() + 6.0):
                return False
        self.emit({"t": "info", "name": "focus recovered", "app": self.spec.platform, "trigger": trigger})
        return True

    def _has_unsure_post_for_pkg(self, pkg: str) -> bool:
        """True when the local posting journal shows an unresolved unsure_after_post for ``pkg``."""
        foreign_plat = next(
            (plat for plat, pkgs in _SOCIAL_APP_PACKAGES.items() if pkg in pkgs),
            "",
        )
        if not foreign_plat:
            return False
        explicit_path = getattr(self, "journal_path", None)
        journal_obj = getattr(self, "journal", None)
        if explicit_path is None and journal_obj is not None:
            explicit_path = getattr(journal_obj, "path", None)
        db_path: Path | None = Path(explicit_path) if explicit_path is not None else None
        is_explicit = db_path is not None
        if db_path is None and isinstance(self.phone, AdbPhone):
            from ..config import Settings

            candidate = Settings.load().db_path
            if candidate.is_file():
                db_path = candidate
        if db_path is None or not db_path.is_file():
            return False
        import sqlite3

        try:
            conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=2.0)
            try:
                rows = conn.execute(
                    """
                    SELECT j.job_id, j.upload_id, j.at
                    FROM journal j
                    WHERE j.platform = ?
                      AND j.event = 'unsure_after_post'
                      AND NOT EXISTS (
                          SELECT 1 FROM journal p
                          WHERE p.event = 'posted'
                            AND (
                                (j.upload_id IS NOT NULL AND p.upload_id = j.upload_id)
                                OR (j.upload_id IS NULL AND p.job_id = j.job_id)
                            )
                      )
                    ORDER BY j.id DESC
                    LIMIT 20
                    """,
                    (foreign_plat,),
                ).fetchall()
            finally:
                conn.close()
        except sqlite3.Error:
            return isinstance(self.phone, AdbPhone) or is_explicit
        if not rows:
            return False
        if is_explicit:
            return True
        refs = [self.wall_clock(), datetime.now(WIB)]
        for _job_id, _upload_id, at_raw in rows:
            try:
                row_dt = datetime.fromisoformat(str(at_raw))
                if row_dt.tzinfo is None:
                    row_dt = row_dt.replace(tzinfo=WIB)
            except ValueError:
                return True
            if any(abs((ref - row_dt).total_seconds()) <= 6 * 3600 for ref in refs):
                return True
        return False

    def _dismiss_foreign_pip(self, elements: list[Element] | None) -> bool:
        """Force-stop any other social app's floating PiP overlay in the same secondary user space."""
        if self.spec.user == 0 or not elements or not hasattr(self.phone, "force_stop"):
            return False
        own_pkgs = set(_SOCIAL_APP_PACKAGES.get(self.spec.platform, ()))
        if self.app_package:
            own_pkgs.add(self.app_package)
        if not own_pkgs:
            return False
        has_own = any(
            (rid := e.resource_id or "") and any(rid.startswith(f"{pkg}:") for pkg in own_pkgs)
            for e in elements
        )
        if not has_own:
            return False
        foreign_pkgs = {
            pkg
            for plat, pkgs in _SOCIAL_APP_PACKAGES.items()
            if plat != self.spec.platform
            for pkg in pkgs
            if pkg not in own_pkgs
        }
        present = sorted({
            pkg for pkg in foreign_pkgs
            if any((e.resource_id or "").startswith(f"{pkg}:") for e in elements)
        })
        if not present:
            return False
        now = self.clock()
        dismissed = False
        for pkg in present:
            if now - self._last_pip_dismiss.get(pkg, -1e9) < 3.0:
                continue
            self._last_pip_dismiss[pkg] = now
            if self._has_unsure_post_for_pkg(pkg):
                continue
            if hasattr(self.phone, "shell"):
                from ..upload_watch import parse_upload_notifications

                try:
                    notif_dump = self.phone.shell("dumpsys notification --noredact", timeout=8) or ""
                except Exception as exc:  # noqa: BLE001
                    if _is_fatal_stop(exc):
                        raise
                    if isinstance(self.phone, AdbPhone):
                        continue
                    notif_dump = ""
                if isinstance(self.phone, AdbPhone):
                    if not notif_dump or (
                        "Notification Manager" not in notif_dump
                        and "NotificationRecord(" not in notif_dump
                    ):
                        continue
                if notif_dump and parse_upload_notifications(notif_dump, pkg, user=self.spec.user).active:
                    continue
            try:
                self.phone.force_stop(pkg, user=self.spec.user)
                dismissed = True
                self.emit({
                    "t": "info",
                    "name": "foreign pip dismissed",
                    "package": pkg,
                    "platform": self.spec.platform,
                    "user": self.spec.user,
                })
            except Exception as exc:  # noqa: BLE001 - best-effort PiP cleanup
                if _is_fatal_stop(exc):
                    raise
        if dismissed:
            self.sleep(0.6)
            if hasattr(self.screen, "elements"):
                try:
                    self.screen.elements()
                except Exception as exc:  # noqa: BLE001
                    if _is_fatal_stop(exc):
                        raise
        return dismissed

    def _remaining_window_s(self) -> float | None:
        """Seconds remaining before warmup cutoff or spec.must_finish_by, or None if unbounded in build mode."""
        now_dt = self.wall_clock()
        rem: float | None = None
        if not build_mode():
            if not warmup_active_allowed(now_dt):
                return 0.0
            rem = warmup_seconds_left(now_dt)
        if self.spec.must_finish_by is not None:
            by_s = max(0.0, (self.spec.must_finish_by - now_dt).total_seconds())
            rem = by_s if rem is None else min(rem, by_s)
        return rem

    def _check_vpn(self) -> None:
        from ..vpn import vpn_ready, vpn_state

        self._last_vpn = self.clock()
        state: dict[str, object] = {}
        try:
            if isinstance(self.phone, AdbPhone):
                state = vpn_state(self.phone, self.spec.user, deadline=time.monotonic() + 5.0)
            else:
                state = vpn_state(self.phone, self.spec.user)
            ready = vpn_ready(state)
        except Exception as exc:  # noqa: BLE001 - a failed probe takes the same recovery path as a down tunnel
            if _is_fatal_stop(exc):
                raise
            ready = False
        if (
            not ready
            and isinstance(self.phone, AdbPhone)
            and state.get("sfa_alive") is None
            and not state.get("always_on_app")
        ):
            try:
                state = vpn_state(self.phone, self.spec.user, deadline=time.monotonic() + 5.0)
                ready = vpn_ready(state)
            except Exception as exc:  # noqa: BLE001
                if _is_fatal_stop(exc):
                    raise
                ready = False
        if ready:
            return
        deadline = self.clock() + 10.0
        if not self.ensure_vpn():
            raise SessionCutoff("vpn_dropped", f"space {self.spec.user} VPN dropped")
        now_after = self.clock()
        resume_deadline = max(deadline, now_after + 6.0) if isinstance(self.phone, AdbPhone) else deadline
        win_rem = self._remaining_window_s()
        if win_rem is not None:
            if win_rem <= 0.0:
                raise SessionCutoff("window_cutoff", "warmup deadline or window cutoff reached during VPN recovery")
            resume_deadline = min(resume_deadline, now_after + win_rem)
        if not self._resume_app_after_vpn(resume_deadline):
            raise SessionCutoff("vpn_resume_failed", f"space {self.spec.user} VPN recovered but {self.app_package} lost focus")
        self._last_vpn = self.clock()

    def _resume_app_after_vpn(self, deadline: float) -> bool:
        """Restore the same app and user after SFA or the notification shade takes focus."""
        from ..vpn import recovery_foreground, start_recovery_app

        if not self.app_package:
            return True
        user = self.spec.user
        if isinstance(self.phone, FakePhone):
            # FakePhone records the launch without simulating a change of Android window.
            if self.phone.fore_app()[0] != self.app_package:
                self.phone.start_app(self.app_package, user)
            return True
        target = (self.app_package, user)
        is_adb = isinstance(self.phone, AdbPhone)

        def _still_allowed() -> bool:
            if self.clock() > deadline:
                return False
            win_rem = self._remaining_window_s()
            return win_rem is None or win_rem > 0.0

        def foreground() -> tuple[str, int] | None:
            rem = deadline - self.clock()
            win_rem = self._remaining_window_s()
            if win_rem is not None:
                rem = min(rem, win_rem)
            if rem <= 0:
                return None
            cap = 2.5 if is_adb else 0.6
            return recovery_foreground(self.phone, min(cap, rem))

        if foreground() == target:
            return _still_allowed()
        rem_collapse = deadline - self.clock()
        win_rem = self._remaining_window_s()
        if win_rem is not None:
            rem_collapse = min(rem_collapse, win_rem)
        timeout = min(2.0 if is_adb else 0.6, rem_collapse)
        if timeout <= 0:
            return False
        try:
            self.phone.shell("cmd statusbar collapse", timeout=timeout)
        except Exception as exc:  # noqa: BLE001 - the shade may already be closed
            if _is_fatal_stop(exc):
                raise
        if foreground() == target:
            return _still_allowed()
        rem_start = deadline - self.clock()
        win_rem = self._remaining_window_s()
        if win_rem is not None:
            rem_start = min(rem_start, win_rem)
        if rem_start <= 0:
            return False
        try:
            start_recovery_app(self.phone, self.app_package, user, min(3.0 if is_adb else 1.5, rem_start))
        except Exception as exc:  # noqa: BLE001
            if _is_fatal_stop(exc):
                raise
            log.info("warmup: could not bring %s back after the VPN restart (%s)", self.app_package, type(exc).__name__)
        while self.clock() < deadline:
            win_rem = self._remaining_window_s()
            if win_rem is not None and win_rem <= 0.0:
                return False
            if foreground() == target:
                return _still_allowed()
            sleep_cap = deadline - self.clock()
            if win_rem is not None:
                sleep_cap = min(sleep_cap, win_rem)
            if sleep_cap <= 0.0:
                return False
            self.sleep(min(0.25, sleep_cap))
        return False

    def pause(self, base_s: float, *, jitter: float = 0.28, min_s: float = 0.15) -> float:
        """Sleep for a jittered human reaction pause instead of a machine-exact constant delay."""
        if base_s <= 0:
            return 0.0
        scale = self.rng.uniform(max(0.4, 1.0 - jitter), 1.0 + jitter)
        actual = max(min_s, base_s * scale)
        self.sleep(actual)
        return actual

    def submit_search(self) -> None:
        """Submit an active search field by tapping the soft-keyboard Search/Enter key when possible."""
        width, height = self.screen.size()
        tap_xy = getattr(self.screen, "tap_xy", None)
        if callable(tap_xy) and not hasattr(self.screen, "state"):
            # Bottom-right IME action key (Search / Enter / Go) on standard 1080x2460 portrait keyboards
            ix = int(round(width * self.rng.uniform(0.885, 0.935)))
            iy = int(round(height * self.rng.uniform(0.905, 0.945)))
            try:
                tap_xy(ix, iy)
                return
            except Exception as exc:  # noqa: BLE001 - fall back to keyevent if tap_xy fails
                if _is_fatal_stop(exc):
                    raise
        self.phone.shell("input keyevent 66", timeout=15)

    def watch_slice_loop(self, total_s: float) -> float:
        """Sleep through a video watch in <=5 s VPN-guarded slices while detaching u2 during long passive watches."""
        if total_s <= 0:
            self._watch_target_s = 0.0
            self._active_len_tracker = None
            return 0.0
        tracker = self._active_len_tracker
        if (
            total_s >= 4.0
            and (tracker is None or not tracker.is_active())
            and not getattr(self, "_playback_proof_active", False)
        ):
            detach = getattr(self.screen, "detach", None)
            if callable(detach):
                try:
                    detach()
                except Exception as exc:  # noqa: BLE001
                    if _is_fatal_stop(exc):
                        raise
        slice_hi = 5.0 if self.ensure_vpn is not None else 5.5
        target_s = float(total_s)
        self._watch_target_s = target_s
        spent = 0.0
        is_adb = isinstance(self.phone, AdbPhone)
        loop_t0 = self.clock()
        tracker_sampled = False

        def _credit(delta: float) -> None:
            nonlocal spent
            if delta <= 0:
                return
            spent += delta
            self.watch_s += delta
            if self.item is None:
                # A watch with no clip opened (search paths): track it as an unknown clip of typical length.
                self.begin_item("unknown")
            self.item["watched_s"] += delta

        def _run_env_check() -> None:
            nonlocal loop_t0
            env_t0 = self.clock()
            try:
                self.check_environment()
            finally:
                env_dt = max(0.0, self.clock() - env_t0)
                loop_t0 += env_dt

        try:
            checked_entry = False
            if tracker is not None and tracker.is_active():
                _run_env_check()
                checked_entry = True
                tracker.sample(0.0, allow_screen_read=False)
                if is_adb:
                    _credit(max(0.0, (self.clock() - loop_t0) - spent))
            while spent < target_s:
                if checked_entry:
                    checked_entry = False
                else:
                    _run_env_check()
                if spent >= target_s:
                    break
                tracker_active = tracker is not None and tracker.is_active()
                lo_s, hi_s = (2.2, 3.0) if tracker_active else (4.2, slice_hi)
                chunk = min(self.rng.uniform(lo_s, hi_s), target_s - spent)
                self.sleep(chunk)
                step_s = max(chunk, (self.clock() - loop_t0) - spent) if is_adb else chunk
                _credit(step_s)
                found = None
                if tracker_active and (spent < target_s - 0.5 or not tracker_sampled):
                    tracker_sampled = True
                    found = tracker.sample(spent)
                    if is_adb:
                        _credit(max(0.0, (self.clock() - loop_t0) - spent))
                if found is not None:
                    real_len, src = found
                    self.item["est_len_s"] = round(real_len, 1)
                    self.item["len_src"] = src
                    refined = tracker.planned_watch_s(real_len)
                    target_s = spent if (src == "loop" and spent >= refined) else max(spent, refined)
                    self._watch_target_s = target_s
        finally:
            self._active_len_tracker = None
        return spent

    def watch_niche_item(
        self,
        elements: list[Element],
        *,
        limit_s: float | None = None,
        min_watch_s: float = 3.0,
        max_watch_s: float = 85.0,
        keep_open: bool = False,
        image_reason: str = "",
    ) -> tuple[float, bool]:
        """Watch one niche short clip for 70-130% of its UI or live-measured length."""
        texts = [
            f"{e.text} {e.desc}"
            for e in elements
            if not (e.resource_id or "").lower().endswith((":id/desc", ":id/clips_caption_text", ":id/title"))
        ]
        est_len_s, len_src = estimate_clip_len_s(texts, self.spec.platform, test_mode=self.spec.test_mode)
        if (
            self.spec.platform == "tiktok"
            and len_src == "typical"
            and not self.spec.test_mode
            and getattr(self.phone, "serial", "") != "fake:5555"
        ):
            try:
                screen_h = int(self.screen.size()[1]) if hasattr(self.screen, "size") else 2460
            except Exception as exc:  # noqa: BLE001
                if _is_fatal_stop(exc):
                    raise
                screen_h = 2460
            tt_val, tt_bar = find_seekbar_info(elements, "tiktok", screen_h)
            if tt_bar is not None and tt_val is None:
                # TikTok hides the numeric seekbar child (vxb) on short clips (< ~30 s).
                est_len_s = 22.0
        if limit_s is not None and limit_s < min_watch_s:
            return 0.0, False
        eff_max_s = min(max_watch_s, float(limit_s)) if limit_s is not None else max_watch_s
        planned_s, factor = plan_niche_watch_s(
            self.rng, est_len_s, test_mode=self.spec.test_mode, min_s=min_watch_s, max_s=eff_max_s,
        )
        mode = "full" if factor >= 1.0 else "watch"
        item = self.begin_item(
            "niche", est_len_s=est_len_s, len_src=len_src, mode=mode, texts=texts, image_reason=image_reason,
        )
        if self.spec.test_mode and item["est_len_s"] != est_len_s:
            planned_s, factor = plan_niche_watch_s(
                self.rng, float(item["est_len_s"]), test_mode=True, min_s=min_watch_s, max_s=eff_max_s,
            )
            item["mode"] = "full" if factor >= 1.0 else "watch"
        item["watch_factor"] = factor
        if not self.spec.test_mode and max_watch_s >= 60.0:
            item["max_watch_s"] = round(float(max_watch_s), 1)
        cap_s = min(planned_s, float(limit_s)) if limit_s is not None else planned_s
        if len_src == "typical" and not self.spec.test_mode:
            self._active_len_tracker = LiveClipLengthTracker(
                self.phone,
                self.screen,
                self.spec.platform,
                elements,
                factor=factor,
                min_s=min_watch_s,
                max_s=eff_max_s,
                clock=self.clock,
            )
        else:
            self._active_len_tracker = None
        try:
            spent = self.watch_slice_loop(cap_s)
            final_target = float(self._watch_target_s if self._watch_target_s is not None else cap_s)
            full = spent >= min_watch_s and spent >= final_target - 0.25 and self.effective_item_pct() >= 0.70 - 1e-3
            return spent, full
        finally:
            if not keep_open:
                self.end_item()

    def swipe_prev_feed_item(self) -> None:
        """Occasional natural human scroll-back to briefly re-view the previous clip."""
        self.end_item()
        width, height = self.screen.size()
        x0 = self.rng.uniform(0.38 * width, 0.68 * width)
        plan = self.human.curve_swipe(
            (x0, self.rng.uniform(0.28 * height, 0.38 * height)),
            (x0 + self.rng.uniform(-35, 35), self.rng.uniform(0.72 * height, 0.82 * height)),
            width=width,
            height=height,
            duration_s=self.rng.uniform(0.24, 0.42),
        )
        if hasattr(self.screen, "swipe_curve"):
            self.screen.swipe_curve(plan)
        else:
            sx, sy = plan.points[0]
            ex, ey = plan.points[-1]
            self.phone.swipe(sx, sy, ex, ey, int(round(plan.duration_s * 1000)))
        self.pause(0.55)

    def maybe_scroll_back(self, *, prob: float = 0.07) -> bool:
        """With small probability (off in test_mode), briefly scroll back to re-watch a clip then return."""
        if self.spec.test_mode or self.videos_seen < 2 or self.rng.random() >= prob:
            return False
        self.swipe_prev_feed_item()
        self.begin_item("unknown", mode="scroll_back")
        self.watch_slice_loop(self.rng.uniform(3.0, 7.5))
        self.swipe_next_feed_item()
        return True

    def safe_tap(self, element: Element) -> bool:
        """Tap only when ``element`` is safe for warmup (never upload/share/system nav)."""
        if not is_safe_warmup_target(element):
            log.warning("warmup: refused tap on forbidden target %r/%r", element.text, element.desc)
            return False
        self.screen.tap(element)
        return True

    def _do_swipe_plan(self, plan) -> None:
        if hasattr(self.screen, "swipe_curve"):
            self.screen.swipe_curve(plan)
        else:
            x0, y0 = plan.points[0]
            x1, y1 = plan.points[-1]
            self.phone.swipe(x0, y0, x1, y1, int(round(plan.duration_s * 1000)))
        self.sleep(max(0.35, self.human.post_tap_pause_s() * self.rng.uniform(0.8, 1.8)))

    def swipe_next_feed_item(self) -> None:
        """Execute a human Bezier feed swipe and natural post-swipe pause, retrying once if stuck."""
        self.end_item()
        width, height = self.screen.size()
        before_fp = self._last_feed_fp if getattr(self, "_last_feed_fp", None) is not None else self._feed_fingerprint()
        self._do_swipe_plan(self.human.feed_swipe(width, height))
        after_fp = self._feed_fingerprint()
        moved = before_fp is None or after_fp is None or after_fp != before_fp
        self.emit({"t": "feed_swipe", "app": self.spec.platform, "moved": moved, "retry": False})
        if not moved:
            x_center = self.human.persona.swipe_x_bias if self.human.persona is not None else 0.54
            x0 = max(0.22 * width, min(0.78 * width, x_center * width))
            retry_plan = self.human.curve_swipe(
                (x0, 0.80 * height),
                (x0, 0.20 * height),
                width=width,
                height=height,
                duration_s=self.rng.uniform(0.45, 0.60),
                clamp_edges=True,
            )
            self._do_swipe_plan(retry_plan)
            after_fp = self._feed_fingerprint()
            retry_moved = before_fp is None or after_fp is None or after_fp != before_fp
            self.emit({"t": "feed_swipe", "app": self.spec.platform, "moved": retry_moved, "retry": True})
        self._check_feed_moved(fp=after_fp, prev=before_fp)

    # 2026-12-11: the posting robot swiped on non-feed screens ("screen did not change") and nobody noticed for
    # minutes. Warmup had no check at all. 3 swipes on the same screen -> one Back press to leave the page;
    # if the feed is still stuck after 2 such tries, end the session cleanly (`feed_stuck`).
    FEED_STUCK_SWIPES = 3
    FEED_STUCK_RECOVERIES = 2

    _VOLATILE_FP_IDS = (":id/scrubber", ":id/dvc", ":id/tv_upvote", ":id/vxb", ":id/video_player_progress")
    _YT_ELAPSED_SEEK_RE = re.compile(
        r"^\d+\s+minutes?\s+\d+\s+seconds?\s+(of\s+\d+\s+minutes?\s+\d+\s+seconds?)$",
        re.IGNORECASE,
    )

    def _feed_fingerprint(self) -> tuple[str, ...] | None:
        try:
            els = self.screen.elements()
        except Exception as exc:  # noqa: BLE001 - a missed read never counts as stuck
            if _is_fatal_stop(exc):
                raise
            return None
        words = sorted(
            f"{e.text}|{self._YT_ELAPSED_SEEK_RE.sub(r'\1', (e.desc or '').strip())}"
            for e in els
            if (e.text or e.desc)
            and not (e.resource_id or "").startswith("com.android.systemui:")
            and not (e.resource_id or "").endswith(self._VOLATILE_FP_IDS)
        )
        return tuple(words) or None

    def _check_feed_moved(self, *, fp: tuple[str, ...] | None = None, prev: tuple[str, ...] | None = None) -> None:
        if fp is None:
            fp = self._feed_fingerprint()
        last = getattr(self, "_last_feed_fp", None) if prev is None else prev
        self._last_feed_fp = fp
        if fp is None or last is None or fp != last:
            self._feed_stuck = 0
            return
        self._feed_stuck = getattr(self, "_feed_stuck", 0) + 1
        log.warning("warmup: feed did not move after a swipe (%d/%d)", self._feed_stuck, self.FEED_STUCK_SWIPES)
        if self._feed_stuck < self.FEED_STUCK_SWIPES:
            return
        self._feed_stuck = 0
        self._feed_recoveries = getattr(self, "_feed_recoveries", 0) + 1
        if self._feed_recoveries > self.FEED_STUCK_RECOVERIES:
            raise SessionCutoff("feed_stuck", "the feed did not move after repeated swipes and Back presses")
        log.warning("warmup: pressing Back to leave a page that does not scroll (try %d)", self._feed_recoveries)
        self.screen.press_back()
        self.sleep(1.0)
        self._last_feed_fp = None

    def scroll_comment_sheet(self) -> float:
        """Scroll inside an open comment sheet for 5-15 s (1.2-2.0 s in test mode)."""
        dwell = self.rng.uniform(1.2, 2.0) if self.spec.test_mode else self.rng.uniform(*READ_COMMENTS_S)
        width, height = self.screen.size()
        scrolls = 1 if self.spec.test_mode else self.rng.randint(1, 3)
        started = self.clock()
        for _ in range(scrolls):
            self.sleep(dwell / (scrolls + 1))
            self.check_environment()
            x0 = self.rng.uniform(0.35 * width, 0.65 * width)
            plan = self.human.curve_swipe(
                (x0, 0.76 * height),
                (x0 + self.rng.uniform(-25, 25), 0.48 * height),
                width=width,
                height=height,
                duration_s=self.rng.uniform(0.22, 0.36),
            )
            if hasattr(self.screen, "swipe_curve"):
                self.screen.swipe_curve(plan)
        rem = max(0.0, dwell - (self.clock() - started))
        if rem > 0:
            self.sleep(rem)
        return self.clock() - started

    def request_comment(self, title: str, creator: str = "", description: str = "") -> str | None:
        """Fetch one validated comment from ``canned_comments`` or ``spec.comment_cmd``."""
        if self.spec.canned_comments:
            if self._canned_idx < len(self.spec.canned_comments):
                val = self.spec.canned_comments[self._canned_idx].strip()
                self._canned_idx += 1
                return val or None
            return None
        if not self.spec.comment_cmd:
            return None
        payload = json.dumps(
            {
                "title": title[:200],
                "creator": creator[:80],
                "description": description[:400],
                "platform": self.spec.platform,
            },
            ensure_ascii=False,
        )
        try:
            done = subprocess.run(
                self.spec.comment_cmd,
                input=payload,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=45,
            )
            if done.returncode != 0 or not (done.stdout or "").strip():
                return None
            data = json.loads(done.stdout.strip().splitlines()[-1])
            text = str(data.get("comment") or "").strip()
            return text or None
        except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
            log.warning("warmup: comment callback failed: %s", exc)
            return None

    def emit_engagement(
        self,
        action_type: str,
        target_id: str,
        *,
        target_kind: str = "video",
        author_handle: str = "",
        url: str = "",
        niche: str = "",
        text: str = "",
        backfill: bool = False,
    ) -> None:
        """Record an engagement locally and emit it immediately so ClipMaker updates warmup.db live."""
        self.engaged.setdefault(action_type, set()).add(target_id)
        if not backfill:
            if action_type == "like":
                self.likes += 1
                hint = author_handle or text
                if hint:
                    record_liked_hint(
                        self.spec.profile_id,
                        self.spec.platform,
                        hint,
                        path=self.spec.like_stick_path,
                    )
            elif action_type == "save":
                self.saves += 1
            elif action_type == "follow":
                self.follows += 1
            elif action_type == "subscribe":
                self.subscribes += 1
            elif action_type == "comment":
                self.comments += 1
            if action_type in ("like", "save", "follow", "subscribe", "comment"):
                self.note_write(action_type)
        self.emit(
            {
                "t": "engagement",
                "job": self.spec.job_id,
                "profile_id": self.spec.profile_id,
                "platform": self.spec.platform,
                "day_index": self.spec.day_index,
                "action_type": action_type,
                "target_id": target_id,
                "target_kind": target_kind,
                "author_handle": author_handle,
                "url": url,
                "niche": niche,
                "text": text,
                "backfill": backfill,
            }
        )

    def emit_search(
        self,
        query: str,
        *,
        ok: bool = True,
        off_niche: bool = False,
        kind: str | None = None,
        preserve_active_source: bool = False,
    ) -> None:
        """Emit a search event for ``warmup_actions`` logging."""
        self.end_item()
        if not off_niche:
            self.search_plan.mark_query_used(
                query,
                ok=ok,
                kind=kind,
                preserve_active_source=preserve_active_source,
            )
            if ok:
                self.searches += 1
        else:
            self.search_plan.clear_active_query()
        self.emit(
            {
                "t": "search",
                "job": self.spec.job_id,
                "profile_id": self.spec.profile_id,
                "platform": self.spec.platform,
                "day_index": self.spec.day_index,
                "query": query,
                "ok": ok,
                "off_niche": off_niche,
            }
        )

    def emit_profile_setup(
        self,
        ok: bool,
        *,
        verified: dict[str, Any] | None = None,
        error: str = "",
        dry_run: bool = False,
    ) -> None:
        """Emit a ``profile_setup`` event so ClipMaker logs PFP/name/bio results live."""
        self.profile_setup_ok = ok
        self.emit(
            {
                "t": "profile_setup",
                "job": self.spec.job_id,
                "profile_id": self.spec.profile_id,
                "platform": self.spec.platform,
                "day_index": self.spec.day_index,
                "ok": ok,
                "dry_run": dry_run,
                "verified": verified or {},
                "error": error,
            }
        )

    def build_result(
        self,
        outcome: str = "done",
        reason: str | None = None,
        *,
        reason_code: str | None = None,
    ) -> WarmupResult:
        if self.last_battery_temp_c is None:
            try:
                bat = self.phone.battery()
                if bat is not None:
                    self.last_battery_temp_c = float(bat.temperature_c)
            except Exception:  # noqa: BLE001
                pass
        stats = self.watch_stats()
        self.end_item()
        return WarmupResult(
            profile_id=self.spec.profile_id,
            platform=self.spec.platform,
            outcome=outcome,
            watch_s=int(round(self.watch_s)),
            videos_seen=self.videos_seen,
            likes=self.likes,
            saves=self.saves,
            follows=self.follows,
            subscribes=self.subscribes,
            comments=self.comments,
            comments_read=self.comments_read,
            comments_liked=self.comments_liked,
            searches=self.searches,
            off_niche_videos=self.off_niche_videos,
            profile_setup_ok=self.profile_setup_ok,
            handle=self.handle,
            channel_name=self.channel_name,
            reason=reason,
            reason_code=reason_code,
            battery_temp_c=self.last_battery_temp_c,
            like_stick_ok=self.like_stick_ok,
            fyp_niche_ratio=self.fyp_niche_ratio,
            fyp_gate_passed=self.fyp_gate_passed,
            writes=self.writes,
            writes_refused=dict(self.writes_refused),
            watch_stats=stats,
            health=self.health_guard.summary() if self.health_guard is not None else None,
        )

    def shot(self, name: str) -> None:
        if not self.shots_dir:
            return
        try:
            self.screen.screenshot(self.shots_dir / f"warmup-{self.spec.platform}-{name}-{datetime.now(WIB):%H%M%S}.png")
        except Exception:  # noqa: BLE001
            pass

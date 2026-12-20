"""Shared S3 seed-and-steer primitives: strict handle matching, seed rotation, query hygiene, and search budget."""

from __future__ import annotations

import json
import logging
import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, TypeVar

from ..config import Settings
from ..ui import Element
from ..window import build_mode
from .creators import platform_seed_allowlist, seed_creators
from .plan import is_own_account
from .search_budget import (
    _atomic_write_json,
    can_live_search,
    default_ledger_path,
    normalize_app,
    record_live_search,
)

if TYPE_CHECKING:
    from .base import WarmupSessionDriver

log = logging.getLogger("robotapp")

_T = TypeVar("_T")

MAX_SEED_PHASE_S = 330.0  # 5.5 min hard cap so seed phase stays <= 6.0 min
# YouTube seed phase also watches 2 long-form videos at 3-5.5 min each (YT-WATCH-1, Recipe:370) plus 3 Shorts.
MAX_YT_SEED_PHASE_S = 900.0  # 15 min hard cap for the YouTube seed phase
NSF2_LONG_SESSION_TARGET_VERIFIED = 10
NSF2_MAX_ZERO_YIELD_ATTEMPTS = 5
NSF2_MAX_RAW_WATCH_ATTEMPTS = 24


def nsf2_verified_watch_count(driver: WarmupSessionDriver) -> int | None:
    """Return strict opt-in verified watch count when the driver exposes ``nsf2_verified_count``."""
    callback = getattr(driver, "nsf2_verified_count", None)
    if not callable(callback):
        return None
    return max(0, int(callback()))


@dataclass
class Nsf2VerifiedLoopState:
    """Track verified-credit progress and bounded zero-yield exits for opt-in NSF2 long sessions."""

    driver: WarmupSessionDriver
    target: int = NSF2_LONG_SESSION_TARGET_VERIFIED
    max_zero_yield: int = NSF2_MAX_ZERO_YIELD_ATTEMPTS
    max_raw_attempts: int = NSF2_MAX_RAW_WATCH_ATTEMPTS
    raw_full_watches: int = 0
    zero_yield_streak: int = 0
    last_verified: int | None = None

    def __post_init__(self) -> None:
        self.last_verified = nsf2_verified_watch_count(self.driver)

    @property
    def uses_verified_callback(self) -> bool:
        return callable(getattr(self.driver, "nsf2_verified_count", None))

    def verified_count(self) -> int | None:
        return nsf2_verified_watch_count(self.driver)

    def target_reached(self) -> bool:
        count = self.verified_count()
        if count is not None:
            return count >= self.target
        return self.raw_full_watches >= self.target

    def exhausted(self) -> bool:
        if self.target_reached():
            return True
        if not self.uses_verified_callback:
            return False
        return (
            self.zero_yield_streak >= self.max_zero_yield
            or self.raw_full_watches >= self.max_raw_attempts
        )

    def remaining_needed(self) -> int:
        count = self.verified_count()
        if count is not None:
            return max(0, self.target - count)
        return max(0, self.target - self.raw_full_watches)

    def record_full_watch(self) -> bool:
        """Record one completed full watch attempt and return True if the loop should stop."""
        self.raw_full_watches += 1
        count = self.verified_count()
        if count is None:
            return self.raw_full_watches >= self.target
        prev = 0 if self.last_verified is None else self.last_verified
        if count > prev:
            self.zero_yield_streak = 0
        else:
            self.zero_yield_streak += 1
        self.last_verified = count
        return self.exhausted()

_PHRASE_TAILS_RE = re.compile(
    r"(?:\s+(?:funny\s+moments|best\s+moments|moments|clips|highlights|expedia\s+stream|travel|stream|videos|karaoke|compilation|gameplay|debut))+$",
    re.IGNORECASE,
)


# U+FFFC is an inline image in the text (TikTok's verified badge after a handle, seen live 2026-12-14 as
# "@hololive_official\ufffc"): it is not a bidi mark, but it is never part of a handle either.
_NOT_HANDLE_CHARS = frozenset("\ufffc")


def strip_bidi(text: str) -> str:
    """Remove Unicode format/bidi control chars (e.g. LRM/LRI/PDI) and inline-image marks from handles."""
    return "".join(
        ch for ch in (text or "") if unicodedata.category(ch) != "Cf" and ch not in _NOT_HANDLE_CHARS
    ).strip()


def norm_handle_strict(text: str) -> str:
    """Normalize a creator handle to bare lowercase ASCII-ish handle without @ or bidi marks."""
    return strip_bidi(text).lstrip("@").strip().lower()


def handles_equal(actual: str, expected: str) -> bool:
    """Strict non-empty equality after stripping @ and Unicode Cf bidi chars."""
    a = norm_handle_strict(actual)
    b = norm_handle_strict(expected)
    return bool(a and b and a == b)


@dataclass(frozen=True)
class SeedTarget:
    """A concrete creator search + profile verification target."""

    query: str
    handle: str
    verified_title: str = ""
    alternate_handles: tuple[str, ...] = ()
    verified_titles: tuple[tuple[str, str], ...] = ()

    def title_for(self, handle: str) -> str:
        """Return the verified title for this handle, if configured."""
        for known, title in self.verified_titles:
            if handles_equal(handle, known):
                return title
        return self.verified_title if handles_equal(handle, self.handle) else ""

    def all_handles(self) -> tuple[str, ...]:
        titled = (handle for handle, _ in self.verified_titles)
        return tuple(dict.fromkeys((self.handle, *self.alternate_handles, *titled)))


def creator_query_from_text(raw: str) -> str:
    """Strip generic multi-word phrase tails so creator-name search succeeds on IG/TT/YT."""
    cleaned = " ".join(strip_bidi(raw).lstrip("@").split())
    if not cleaned:
        return ""
    stripped = _PHRASE_TAILS_RE.sub("", cleaned).strip()
    return stripped or cleaned


def pick_seed_targets(
    brand: str, app: str, *, used_handles: set[str] | None = None, recent_handles: set[str] | None = None,
) -> list[SeedTarget]:
    """Rank unused creators, putting fresh primary handles before recently watched ones.

    Without a history, keep legacy inline search fallbacks for callers that use them.
    The verified titles still cover every configured alias.
    """
    used = {norm_handle_strict(handle) for handle in used_handles or ()}
    seen = set(used)
    recent = {norm_handle_strict(handle) for handle in recent_handles or ()}
    allowlist = platform_seed_allowlist(brand, app)
    fresh: list[SeedTarget] = []
    fallback: list[SeedTarget] = []
    for entry in seed_creators(brand, platform=app):
        primary = norm_handle_strict(entry.get("handle") or "")
        if not primary or primary in seen:
            continue
        alternates = tuple(
            handle for raw in entry.get("alternate_handles", ())
            if (handle := norm_handle_strict(raw)) and handle not in used and handle != primary
        )
        if primary not in recent:
            alternates = tuple(handle for handle in alternates if handle not in recent)
        titles = tuple(
            (handle, title) for handle in (primary, *alternates)
            if (title := allowlist.get(handle, {}).get("verified_title"))
        )
        legacy = entry.get("legacy_alternate_handles")
        if recent_handles is None and legacy is not None:
            legacy_handles = {norm_handle_strict(handle) for handle in legacy}
            alternates = tuple(handle for handle in alternates if handle in legacy_handles)
        target = SeedTarget(
            query=entry.get("name") or primary,
            handle=primary,
            verified_title=entry.get("verified_title") or "",
            alternate_handles=alternates,
            verified_titles=titles,
        )
        (fallback if primary in recent else fresh).append(target)
        seen.add(primary)
    return fresh + fallback


def verify_allowlisted_handle(actual_handle: str, target: SeedTarget, *, allowlist: set[str] | None = None) -> str:
    """Return the normalized identity if the handle matches the target and any supplied allowlist."""
    raw = strip_bidi(actual_handle)
    if not raw.isascii():
        return ""
    actual = norm_handle_strict(raw)
    if not actual or not any(handles_equal(actual, expected) for expected in target.all_handles()):
        return ""
    if allowlist is not None and not any(handles_equal(actual, allowed) for allowed in allowlist):
        return ""
    return actual


def _recent_seed_ledger(path: Path | None) -> Path:
    return Path(path) if path is not None else Settings().data_dir / "sst-tmp" / "recent_seeds.json"


def _read_recent_seeds(path: Path) -> dict[str, list[str]]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {
        app: [handle for handle in handles if isinstance(handle, str)]
        for app, handles in data.items()
        if isinstance(handles, list)
    }


def recent_seeded_handles(app: str, *, ledger_path: Path | None = None, limit: int = 8) -> set[str]:
    """Return up to the last limit distinct seed handles for the app."""
    handles = _read_recent_seeds(_recent_seed_ledger(ledger_path)).get(normalize_app(app), [])
    return set(handles[:max(0, limit)])


def record_seeded_handle(app: str, handle: str, *, ledger_path: Path | None = None) -> None:
    """Move the verified handle to the front of its app history and atomically save it."""
    handle = norm_handle_strict(handle)
    if not handle:
        return
    path = _recent_seed_ledger(ledger_path)
    app = normalize_app(app)
    data = _read_recent_seeds(path)
    data[app] = [handle, *(old for old in data.get(app, ()) if old != handle)]
    _atomic_write_json(path, data)


def seed_watch_budget_s(
    session_target_s: float, *, watched_s: float = 0.0, target_niche_share: float = 0.85,
    max_phase_s: float = MAX_SEED_PHASE_S,
) -> float:
    """Return the time left to reach the desired seed watch share, limited by the phase cap."""
    target_s = max(0.0, session_target_s) * min(1.0, max(0.0, target_niche_share))
    return max(0.0, min(max_phase_s, target_s - max(0.0, watched_s)))


def run_seed_phase(
    driver: WarmupSessionDriver,
    seed_video: Callable[..., bool | str],
    attempted_handles: set[str],
    *,
    max_phase_s: float = MAX_SEED_PHASE_S,
) -> bool:
    """Try a verified creator within the remaining watch and seed budgets."""
    spec = driver.spec
    start = driver.clock()
    remaining_watch = float(spec.targets.get("watch_time_s") or 0) - driver.watch_s
    long_session = getattr(driver, "nsf2_long_session", False) is True
    if remaining_watch <= 0:
        deadline = start
    else:
        phase_cap_s = max(0.0, max_phase_s)
        if long_session:
            phase_cap_s = max(phase_cap_s, min(1800.0, remaining_watch + max_phase_s))
        deadline = start + phase_cap_s
        must_finish_by = getattr(spec, "must_finish_by", None)
        if must_finish_by is not None:
            now_dt = driver.wall_clock()
            if now_dt is not None:
                hard_left_s = max(0.0, (must_finish_by - now_dt).total_seconds())
                deadline = min(deadline, start + hard_left_s)
    own_handles = spec.own_handles | {spec.account_handle}
    excluded = attempted_handles | {norm_handle_strict(handle) for handle in own_handles}
    search_ledger = driver.search_ledger_path
    rotate = search_ledger is not None or not _is_fake_phone(driver.phone)
    seed_ledger = Path(search_ledger).with_name("recent_seeds.json") if search_ledger is not None else None
    recent = set()
    if rotate:
        try:
            recent = recent_seeded_handles(spec.platform, ledger_path=seed_ledger)
        except OSError:
            log.warning("Could not read the %s seed history", spec.platform)
    targets = pick_seed_targets(
        driver.brand_ref(), spec.platform, used_handles=excluded, recent_handles=recent if rotate else None,
    )
    if getattr(driver, "search_plan", None) is not None:
        targets = driver.search_plan.rank_seed_targets(targets)
    if _is_fake_phone(driver.phone) and attempted_handles:
        # A replay phone can only open profiles present in its fixture.
        fixture_handles = getattr(getattr(driver, "screen", None), "expected_seed_handles", ())
        if fixture_handles:
            targets = [
                target for target in targets
                if any(verify_allowlisted_handle(handle, target) for handle in fixture_handles)
            ]
    for target in targets:
        if driver.clock() >= deadline:
            break
        if not target.handle or is_own_account(target.handle, spec.own_handles | {spec.account_handle}):
            continue
        allowed, _ = live_search_allowed(driver.phone, spec.platform, ledger_path=driver.search_ledger_path, now=driver.wall_clock())
        if not allowed:
            break
        result = seed_video(target, seed_deadline_t=deadline)
        chosen = norm_handle_strict(result) if isinstance(result, str) else target.handle
        attempted_handles.add(chosen)
        if result:
            verified = verify_allowlisted_handle(chosen, target)
            if getattr(driver, "search_plan", None) is not None:
                driver.search_plan.mark_creator_used(verified or chosen, ok=True)
            if rotate and verified:
                try:
                    record_seeded_handle(spec.platform, verified, ledger_path=seed_ledger)
                except OSError:
                    log.warning("Could not save the %s seed history", spec.platform)
            driver.emit({
                "t": "seed_phase_done", "app": spec.platform, "ok": True,
                "seeded_handles": [chosen], "seed_phase_s": round(driver.clock() - start, 2),
            })
            return True
        if long_session:
            break
    driver.emit({
        "t": "seed_phase_done", "app": spec.platform, "ok": False,
        "seeded_handles": [], "seed_phase_s": round(driver.clock() - start, 2),
    })
    return False


def _is_fake_phone(phone: object) -> bool:
    return getattr(phone, "serial", "") == "fake:5555"


_VTUBERS_BRAND_ID = "a3fbbea9b9fb493bb1473577aa94ad95"
_VTUBERS_USER = 11
_VTUBERS_MODEL = "Infinix_X6815D"
_VTUBERS_HANDLES = {
    "instagram": "horalixscripts8",
    "tiktok": "vtubersclips70",
    "youtube": "vtubersclips90",
}


def _vtubers_build_probe_exempt(phone: object, app: str) -> tuple[bool, str]:
    """Verify strict vtubers build-probe conditions; never trust job JSON flags."""
    if not build_mode():
        return False, ""
    try:
        norm_app = normalize_app(app)
    except ValueError:
        return False, ""
    expected_handle = _VTUBERS_HANDLES.get(norm_app)
    if not expected_handle:
        return False, ""
    if getattr(phone, "expected_model", "") != _VTUBERS_MODEL:
        return False, ""
    if str(getattr(phone, "serial", "") or "").upper().startswith(("SM_", "SM-")):
        return False, ""
    probe = getattr(phone, "_vtubers_build_probe", None)
    if not isinstance(probe, dict) or probe.get("build_probe") is not True:
        return False, ""
    if probe.get("brand_id") != _VTUBERS_BRAND_ID or probe.get("user") != _VTUBERS_USER:
        return False, ""
    if probe.get("app") != norm_app:
        return False, ""
    if not handles_equal(str(probe.get("handle") or ""), expected_handle):
        return False, ""
    return True, f"vtubers build probe ({norm_app}: @{expected_handle})"


def live_search_allowed(
    phone: object,
    app: str,
    *,
    ledger_path: Path | None = None,
    now: datetime | None = None,
) -> tuple[bool, str]:
    """Enforce max 6 live searches/app/WIB day and 20-min spacing for real phones; always allow offline/fake."""
    if _is_fake_phone(phone) and ledger_path is None:
        return (True, "offline")
    resolved = ledger_path or default_ledger_path(Settings().data_dir)
    try:
        allowed, reason = can_live_search(app, ledger_path=resolved, now=now)
    except (OSError, ValueError):
        return False, "search ledger unavailable"
    if allowed:
        return True, reason
    exempt, exempt_reason = _vtubers_build_probe_exempt(phone, app)
    if exempt:
        return True, f"{exempt_reason}; {reason}"
    return False, reason


def reserve_live_search(
    phone: object, app: str, query: str, *, ledger_path: Path | None = None, now: datetime | None = None,
) -> tuple[bool, str]:
    """Reserve an attempt before UI input. The CLI holds PhoneLock for the session."""
    allowed, reason = live_search_allowed(phone, app, ledger_path=ledger_path, now=now)
    if not allowed or (_is_fake_phone(phone) and ledger_path is None):
        return allowed, reason
    resolved = ledger_path or default_ledger_path(Settings().data_dir)
    try:
        record_live_search(app, query, mode="attempt", ok=False, ledger_path=resolved, now=now)
    except (OSError, ValueError):
        return False, "search ledger unavailable"
    return True, reason


_AD_LABEL = re.compile(
    r"^(?:sponsored\b|paid partnership\b|advertisement\b|skip ads?\b|ad(?:\s+\d+(?:\s+of\s+\d+)?)?$)",
    re.IGNORECASE,
)
_YT_SHORTS_BLANK_REJECT_LABELS = frozenset({
    "i'm not interested in this ad.",
    "i'm interested in this ad.",
    "sponsored",
    "paid partnership",
    "skip ad",
    "skip ads",
    "install",
    "download",
    "shop now",
    "visit advertiser",
    "paused",
    "video paused",
    "loading",
    "loading...",
    "buffering",
    "please wait",
    "image attachment",
})
_YT_SHORTS_OCR_ACTION_LABELS = frozenset({"like", "dislike", "comment", "comments", "share", "remix"})
_YT_SHORTS_OCR_COUNTER_RE = re.compile(r"^\d+(?:\.\d+)?[kmb]?$", re.IGNORECASE)
_YT_SHORTS_OCR_HANDLE_RE = re.compile(
    r"@[A-Za-z0-9._-]{3,}|@(?=[\w.-]*[^\W_])[^\x00-\x7f][\w.-]+"
)
_YT_SHORTS_BLANK_FORBIDDEN_IDS = frozenset({
    "immersive_live_preview_player",
    "reel_playback_loading_spinner",
    "search_query",
    "search_edit_text",
    "reel_play_pause_button",
})
_YT_SHORTS_CONTAINER_IDS = frozenset({"reel_watch_player", "reel_player_overlay_root", "reel_time_bar"})
_IG_REEL_SURFACES = (":id/clips_viewer_container", ":id/clips_media_component", ":id/clips_video_container")
_IG_REEL_ACTIONS = (":id/clips_author_username", ":id/like_button", ":id/comment_button")
_TT_VIDEO_SURFACES = (":id/player_view", ":id/video_container_area", ":id/long_press_layout")
_TT_VIDEO_ACTIONS = ("like video.", "read or add comments.", "share video.", "sound:")


def _blank_litho_labels(elements: list[Element]) -> set[str]:
    return {
        value.strip().lower()
        for el in elements
        for value in (el.text, el.desc)
        if value and value.strip()
    }


def is_youtube_blank_litho_shorts_container(elements: list[Element]) -> bool:
    """True for the Infinix YouTube Shorts Litho player surface whose accessibility labels are all blank."""
    ids = {el.resource_id.rsplit("/", 1)[-1] for el in elements if el.resource_id}
    if not _YT_SHORTS_CONTAINER_IDS <= ids:
        return False
    if ids & _YT_SHORTS_BLANK_FORBIDDEN_IDS:
        return False
    labels = _blank_litho_labels(elements)
    if any(_AD_LABEL.match(label) for label in labels):
        return False
    return not bool(labels & _YT_SHORTS_BLANK_REJECT_LABELS)


_YT_LONG_PLAY_PAUSE_IDS = (
    ":id/play_pause_button",
    ":id/player_control_play_pause_replay_button",
)


def is_real_video_player(app: str, elements: list[Element], *, long_form: bool = False) -> bool:
    """Check the player controls exposed on the Infinix Android 13 accessibility surface."""
    try:
        app = normalize_app(app)
    except ValueError:
        return False

    labels = {
        value.strip().lower()
        for el in elements
        if not el.resource_id.endswith((":id/title", ":id/desc", ":id/clips_caption_text"))
        for value in (el.text, el.desc)
        if value.strip()
    }
    ids = {el.resource_id.rsplit("/", 1)[-1] for el in elements if el.resource_id}
    if app == "youtube" and long_form:
        player_el = next(
            (
                el for el in elements
                if el.area > 0
                and (
                    el.says("Video player")
                    or el.resource_id.endswith((":id/watch_player", ":id/player_view", ":id/player_fragment_container"))
                )
            ),
            None,
        )
        # On a portrait watch page, companion "Sponsored" cards live in the feed below the player.
        # Reject only in-player ad labels (overlapping the player box, or unbounded test stubs) and ad player IDs.
        player_bottom = (player_el.bounds[3] + 40) if player_el is not None else None
        if ids & {"ad_progress_text", "ad_countdown", "ad_badge", "skip_ad_button"}:
            return False
        player_labels = {
            value.strip().lower()
            for el in elements
            if not el.resource_id.endswith((":id/title", ":id/desc", ":id/clips_caption_text"))
            and (player_bottom is None or el.bounds == (0, 0, 0, 0) or el.bounds[1] <= player_bottom)
            for value in (el.text, el.desc)
            if value.strip()
        }
        if any(_AD_LABEL.match(label) for label in player_labels):
            return False
        if player_labels & {"i'm not interested in this ad.", "i'm interested in this ad."}:
            return False
        return any(
            el.enabled and el.resource_id.endswith(_YT_LONG_PLAY_PAUSE_IDS) and el.says("Pause video")
            for el in elements
        )
    if any(_AD_LABEL.match(label) for label in labels):
        return False

    if app == "youtube":
        if labels & {"i'm not interested in this ad.", "i'm interested in this ad."}:
            return False
        if ids & {"immersive_live_preview_player", "reel_playback_loading_spinner", "search_query", "search_edit_text"}:
            return False
        if labels & {"image attachment", "please wait"}:
            return False
        reel_boxes = [
            el for el in elements
            if el.area > 0 and el.resource_id.endswith((":id/reel_recycler", ":id/reel_player_page_container"))
        ]
        if reel_boxes and all(
            el.bounds[0] >= 250 and (el.bounds[2] - el.bounds[0]) <= 520
            for el in reel_boxes
        ):
            return False
        if any(el.resource_id.endswith(":id/reel_play_pause_button") for el in elements):
            return any(
                el.enabled and el.resource_id.endswith(":id/reel_play_pause_button") and el.says("Pause video")
                for el in elements
            )
        if not _YT_SHORTS_CONTAINER_IDS <= ids:
            return False
        a11y_labels = {
            value.strip().lower()
            for el in elements
            if el.resource_id != "vision:ocr"
            and not el.resource_id.endswith((":id/title", ":id/desc", ":id/clips_caption_text"))
            for value in (el.text, el.desc)
            if value.strip()
        }
        action = any(
            label == "like this video" or label.startswith("like this video ")
            or (label.startswith("view ") and "comment" in label)
            or label in {"save", "share this video", "remix"} or label.startswith("remix this short")
            for label in a11y_labels
        )
        organic = any(
            label in {"remix", "subscribed"}
            or label.startswith(("remix this short", "go to channel ", "subscribe to ", "channel @"))
            for label in a11y_labels
        )
        has_ocr = any(el.resource_id == "vision:ocr" for el in elements)
        if not has_ocr:
            return action and organic
        all_labels = _blank_litho_labels(elements)
        if any(_AD_LABEL.match(label) for label in all_labels) or (all_labels & _YT_SHORTS_BLANK_REJECT_LABELS):
            return False
        ocr_els = [el for el in elements if el.resource_id == "vision:ocr"]
        ocr_labels = {
            value.strip().lower()
            for el in ocr_els
            for value in (el.text, el.desc)
            if value and value.strip()
        }
        ocr_action = bool(ocr_labels & _YT_SHORTS_OCR_ACTION_LABELS) or any(
            _YT_SHORTS_OCR_COUNTER_RE.match(value.strip())
            and el.bounds[0] >= 780
            for el in ocr_els
            for value in (el.text, el.desc)
            if value and value.strip()
        )
        height = max((el.bounds[3] for el in elements if el.bounds), default=0)
        ocr_organic = any(
            (el.bounds[1] >= 1100 or (height > 0 and el.bounds[1] >= height * 0.45))
            and (
                bool(_YT_SHORTS_OCR_HANDLE_RE.search(value.strip()))
                or value.strip().lower() in {"subscribe", "subscribed", "remix"}
                or value.strip().lower().startswith(("subscribe to ", "remix this short"))
            )
            for el in ocr_els
            for value in (el.text, el.desc)
            if value and value.strip()
        )
        return (action or ocr_action) and (organic or ocr_organic)

    pause = bool(labels & {"pause", "pause video"})
    if app == "instagram":
        if "profile_tab_icon_view" in ids or "instagram home feed" in labels:
            return False
        reel_surface = any(el.resource_id.endswith(_IG_REEL_SURFACES) for el in elements)
        reel_action = any(el.resource_id.endswith(_IG_REEL_ACTIONS) for el in elements)
        player_affordance = pause or any("double tap to play or pause" in label for label in labels)
        return reel_surface and reel_action and player_affordance

    from ..engage import is_live_overlay_text

    if "tf5" in ids or ("videos" in labels and labels & {"reposted videos", "followers"}):
        return False
    overlay = " ".join(sorted(label for label in labels if not label.startswith(_TT_VIDEO_ACTIONS)))
    if labels & {"live", "live room", "live preview", "photo mode", "photo carousel"} or is_live_overlay_text(overlay):
        return False
    player = pause or any(el.resource_id.endswith(_TT_VIDEO_SURFACES) and el.says("Video") for el in elements)
    return player and any(label.startswith(_TT_VIDEO_ACTIONS) for label in labels)


def find_with_ocr_fallback(
    screen: Any,
    finder: Callable[[list[Element]], _T | None],
    *,
    filter_fn: Callable[[list[Element]], list[Element]] | None = None,
    ocr_filter_fn: Callable[[list[Element]], list[Element]] | None = None,
) -> tuple[_T | None, list[Element], bool]:
    """Run `finder` on normal accessibility elements first, falling back to `force_ocr=True` on miss."""
    raw = screen.elements()
    els = filter_fn(raw) if filter_fn else list(raw)
    hit = finder(els)
    if hit is not None:
        return hit, els, False
    try:
        raw_ocr = screen.elements(force_ocr=True)
    except TypeError:
        return None, els, False
    use_ocr_filter = ocr_filter_fn if ocr_filter_fn is not None else filter_fn
    ocr_els = use_ocr_filter(raw_ocr) if use_ocr_filter else list(raw_ocr)
    ocr_hit = finder(ocr_els)
    return ocr_hit, ocr_els, ocr_hit is not None


def find_profile_follow_button(els: list[Element], *, platform: str) -> tuple[Element | None, bool]:
    """Return `(button_el, already_followed)` for Follow/Subscribe on a verified creator profile."""
    if platform == "youtube":
        if any(e.enabled and e.says("Subscribed") for e in els):
            return None, True
        btn = next(
            (
                e
                for e in els
                if e.enabled and (e.says("Subscribe") or (e.desc or "").strip().lower().startswith("subscribe to "))
            ),
            None,
        )
        return btn, False

    if platform == "instagram":
        if any(e.enabled and (e.says("Following") or e.says("Requested")) for e in els):
            return None, True
        btn = next(
            (
                e
                for e in els
                if e.enabled
                and (e.resource_id.endswith(":id/profile_header_follow_button") or e.says("Follow") or e.says("Follow back"))
            ),
            None,
        )
        return btn, False

    # TikTok: ignore `:id/tf5` stat counter labels ("0 Following | Followers | Likes")
    non_stats = [e for e in els if not e.resource_id.endswith(":id/tf5")]
    if any(e.enabled and (e.says("Following") or e.says("Friends") or e.says("Requested")) for e in non_stats):
        return None, True
    btn = next(
        (
            e
            for e in non_stats
            if e.enabled
            and (e.resource_id.endswith(":id/fvz") or e.says("Follow") or e.says("Follow back"))
        ),
        None,
    )
    return btn, False

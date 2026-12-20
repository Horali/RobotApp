"""XML-backed offline replay harness for warmup search, seed, and past failure scenarios."""

from __future__ import annotations

import json
import re
import unicodedata
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from functools import lru_cache
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from ..adb import Battery
from ..errors import NeedsHuman
from ..fake import FakePhone, FakeScreen, fake_warmup_guard
from ..ui import Element, parse_hierarchy_xml
from ..window import WIB
from .base import WarmupSessionDriver, WarmupSpec, filter_app_elements
from .creators import is_niche, seed_creators
from .instagram import InstagramWarmup
from .seed_steer import MAX_SEED_PHASE_S, SeedTarget
from .tiktok import TikTokWarmup
from .youtube import YouTubeWarmup

FIXTURES_ROOT = Path(__file__).resolve().parents[2] / "tests" / "fixtures"
WARMUP_SEARCH_FIXTURES = FIXTURES_ROOT / "warmup_search"
RECONSTRUCTED_FIXTURES = WARMUP_SEARCH_FIXTURES / "reconstructed"

PACKAGES = {
    "tiktok": "com.zhiliaoapp.musically",
    "instagram": "com.instagram.android",
    "youtube": "com.google.android.youtube",
}

DEFAULT_ACTIVITIES = {
    "tiktok": ("com.zhiliaoapp.musically", "com.ss.android.ugc.aweme.main.MainActivity"),
    "instagram": ("com.instagram.android", "com.instagram.mainactivity.InstagramMainActivity"),
    "youtube": ("com.google.android.youtube", "com.google.android.apps.youtube.app.watchwhile.WatchWhileActivity"),
}

_PHRASE_NO_RESULTS = (
    "vtuber clips funny moments",
    "ishowspeed travel",
    "ishowspeed expedia stream",
    "expedia travel deals",
)


def strip_bidi(text: str) -> str:
    """Remove Unicode format/bidi markers such as LRM/LRI/PDI from handles."""
    return "".join(ch for ch in (text or "") if unicodedata.category(ch) != "Cf").strip()


def norm_handle_text(text: str) -> str:
    """Normalize a handle string for exact comparison."""
    return strip_bidi(text).lstrip("@").strip().lower()


def _parse_bounds(raw: str) -> tuple[int, int, int, int]:
    m = re.match(r"\[(-?\d+),(-?\d+)\]\[(-?\d+),(-?\d+)\]", (raw or "").strip())
    if not m:
        return (0, 0, 0, 0)
    return (int(m.group(1)), int(m.group(2)), int(m.group(3)), int(m.group(4)))


@lru_cache(maxsize=64)
def _load_xml_cached(path_str: str) -> tuple[Element, ...]:
    path = Path(path_str)
    xml_text = path.read_text(encoding="utf-8")
    parsed = parse_hierarchy_xml(xml_text)
    if parsed:
        return tuple(parsed)
    root = ET.fromstring(xml_text)
    out: list[Element] = []
    for node in root.iter("node"):
        out.append(
            Element(
                text=node.attrib.get("text", ""),
                desc=node.attrib.get("content-desc", ""),
                resource_id=node.attrib.get("resource-id", ""),
                bounds=_parse_bounds(node.attrib.get("bounds", "")),
                clickable=node.attrib.get("clickable") == "true",
                enabled=node.attrib.get("enabled", "true") == "true",
                selected=node.attrib.get("selected") == "true",
            )
        )
    return tuple(out)


def load_xml_elements(path: Path) -> list[Element]:
    """Load XML nodes using RobotApp's parser, falling back to full tree scan when needed."""
    return list(_load_xml_cached(str(path.resolve())))


@lru_cache(maxsize=32)
def _load_json_cached(path_str: str) -> tuple[Element, ...]:
    body = json.loads(Path(path_str).read_text(encoding="utf-8"))
    raw = body.get("elements") or body.get("nodes") or []
    return tuple(
        Element(
            text=str(e.get("text", "")),
            desc=str(e.get("desc", "")),
            resource_id=str(e.get("resource_id", "")),
            bounds=tuple(int(v) for v in e.get("bounds", [0, 0, 0, 0])),  # type: ignore[arg-type]
            clickable=bool(e.get("clickable", False)),
            enabled=bool(e.get("enabled", True)),
            selected=bool(e.get("selected", False)),
        )
        for e in raw
    )


def load_json_elements(path: Path) -> list[Element]:
    """Load a tests/fixtures/screens/*.json snapshot as Elements."""
    return list(_load_json_cached(str(path.resolve())))


class SimClock:
    """Zero-delay monotonic clock for fast deterministic replay runs."""

    def __init__(self, start: float = 1000.0) -> None:
        self.t = float(start)

    def now(self) -> float:
        return self.t

    def sleep(self, seconds: float) -> None:
        if seconds > 0:
            self.t += float(seconds)


@dataclass
class ReplayMetrics:
    """Telemetry recorded from one offline replay scenario."""

    app: str
    scenario: str
    status: str = "not_run"
    reason: str = ""
    reason_code: str = ""
    exception_type: str = ""
    taps: list[str] = field(default_factory=list)
    swipes: int = 0
    backs: int = 0
    typed_queries: list[dict[str, Any]] = field(default_factory=list)
    systemui_taps: int = 0
    forbidden_write_taps: list[str] = field(default_factory=list)
    opened_profile_handles: list[str] = field(default_factory=list)
    expected_seed_handles: list[str] = field(default_factory=list)
    wrong_profile_opens: list[str] = field(default_factory=list)
    seed_videos_watched_full: int = 0
    feed_items_seen: list[dict[str, Any]] = field(default_factory=list)
    seed_phase_s: float = 0.0
    total_watch_s: float = 0.0
    search_btn_missing: int = 0
    needs_human: bool = False
    captcha_solve_attempts: int = 0

    @property
    def exact_profile_hits(self) -> int:
        if not self.expected_seed_handles:
            return len(self.opened_profile_handles)
        expected = {norm_handle_text(h) for h in self.expected_seed_handles if norm_handle_text(h)}
        return sum(1 for h in self.opened_profile_handles if norm_handle_text(h) in expected)

    @property
    def search_success_pct(self) -> float:
        attempts = max(1, len(self.expected_seed_handles) or len(self.typed_queries) or 1)
        return round(100.0 * min(attempts, self.exact_profile_hits) / attempts, 2)


def _fresh_feed_items() -> list[dict[str, str]]:
    """Return the same deterministic feed before and after any seed watch."""
    niche_pool = [
        ("@hololive_official", "hololive production #vtuber stream highlights and debut"),
        ("@suisei_hosimati_hololive", "星街すいせい #vtuber singing stream karaoke hololive"),
        ("@hololive_english", "hololive English #vtuber funny collab clip #holo"),
        ("@ironmouse", "ironmouse vshojo #vtuber clips chat reaction"),
        ("@nijisanji_en", "NIJISANJI EN #vtuber debut moments and stream highlights"),
        ("@hololive_clips_daily", "VTuber clips compilation hololive daily best moments"),
    ]
    off_pool = [
        ("미어캣족장", "Today's raccoon #raccoon #animals #cute"),
        ("@timnas_daily", "Timnas Indonesia training highlights Shayne"),
        ("@dailykitchen", "60-second garlic butter pasta recipe #cooking"),
        ("@hoops_central", "Buzzer beater 3 pointer highlight NBA"),
        ("@techsetup", "Minimalist laptop desk upgrade 2026"),
        ("@streetinterview", "Asking random people in NYC their favorite song"),
        ("@cars_hub", "Cold start exhaust sound morning drive"),
        ("@travel_vibes", "Hidden beach in Bali sunset walk"),
    ]
    out: list[dict[str, str]] = []
    for idx in range(24):
        pick_niche = idx in (3, 11, 17, 22)
        pool = niche_pool if pick_niche else off_pool
        creator, caption = pool[idx % len(pool)]
        out.append({"creator": creator, "caption": f"{caption} [item #{idx + 1}]"})
    return out


REPLAY_SCENARIOS: dict[str, dict[str, Any]] = {
    "tt_dec5_systemui_home_blocks_search": {
        "app": "tiktok",
        "start_screen": "dec5_profile_systemui",
        "expected_seed_handles": ["suisei_hosimati_hololive"],
        "queries": ["hololive"],
        "description": "Dec 5 6x TikTok search recovery from Profile with SystemUI Home bar",
    },
    "tt_live_kfv_search_button": {
        "app": "tiktok",
        "start_screen": "home",
        "expected_seed_handles": ["suisei_hosimati_hololive"],
        "queries": ["hololive"],
        "description": "Real tt_foryou.xml uses :id/kfv desc='Search' at top-right",
    },
    "tt_play_or_perm_popup_over_search": {
        "app": "tiktok",
        "start_screen": "home",
        "overlay_sequence": ["play_additional_files", "perm_location"],
        "expected_seed_handles": ["suisei_hosimati_hololive"],
        "queries": ["hololive"],
        "description": "Real Play Store popup + Dec 12 Android location dialog over search screen",
    },
    "tt_bidi_handle_and_follow_avoidance": {
        "app": "tiktok",
        "start_screen": "users_results",
        "expected_seed_handles": ["suisei_hosimati_hololive"],
        "queries": ["hololive"],
        "description": "Real tt_results_users_hololive.xml with Cf bidi chars and Follow ufr button",
    },
    "tt_no_typo_search_and_clear_d39": {
        "app": "tiktok",
        "start_screen": "results_top",
        "expected_seed_handles": ["suisei_hosimati_hololive"],
        "queries": ["hololive", "hololive_official"],
        "description": "Multi-query search using :id/d39 Clear button without typo-injecting set_text",
    },
    "tt_dec5_vtubers_seed_profile": {
        "app": "tiktok",
        "start_screen": "home",
        "expected_seed_handles": ["suisei_hosimati_hololive", "hololive_official"],
        "queries": ["hololive", "vtuber clips"],
        "description": "Full end-to-end TikTok Day 1 seed session matching Dec 5 warmup_actions #277/#279",
    },
    "yt_dec5_vtubers_channel_seed": {
        "app": "youtube",
        "start_screen": "home",
        "expected_seed_handles": ["hololive"],
        "queries": ["hololive", "vtuber clips"],
        "description": "Full YouTube Day 1 seed session from Dec 5 warmup_actions #274/#275",
    },
    "ig_phrase_no_results_vs_accounts_seed": {
        "app": "instagram",
        "start_screen": "home",
        "expected_seed_handles": ["hololive_official"],
        "queries": ["hololive", "vtuber clips funny moments"],
        "description": "IG clean creator Accounts -> Reels profile route avoiding phrase No results",
    },
    "ig_dec5_challenge_and_tt_captcha": {
        "app": "instagram",
        "start_screen": "ig_challenge",
        "expected_seed_handles": [],
        "queries": ["hololive"],
        "description": "Dec 5 IG flag #11 ChallengeActivity and TikTok Verify-you-are-human stop guard",
    },
}


class ReplayPhone(FakePhone):
    """FakePhone coupled to XmlReplayScreen foreground & keyevent transitions."""

    def __init__(self, app: str, clock: SimClock) -> None:
        super().__init__(guard=fake_warmup_guard())
        self.app = app
        self.clock = clock
        self.screen_ref: XmlReplayScreen | None = None

    def fore_app(self) -> tuple[str, int]:
        if self.screen_ref is not None:
            pkg, _act = self.screen_ref.current_fore_app()
            return (pkg, 11)
        return (DEFAULT_ACTIVITIES[self.app][0], 11)

    def focused_window(self) -> str:
        if self.screen_ref is not None:
            pkg, act = self.screen_ref.current_fore_app()
            return f"{pkg}/{act}"
        pkg, act = DEFAULT_ACTIVITIES[self.app]
        return f"{pkg}/{act}"

    def shell(self, command: str, timeout: int = 60) -> str:
        res = super().shell(command, timeout=timeout)
        if command.strip() == "input keyevent 66" and self.screen_ref is not None:
            self.screen_ref.on_submit()
        return res


class XmlReplayScreen(FakeScreen):
    """Offline interactive screen driven by real & reconstructed UI XML fixtures."""

    def __init__(
        self,
        app: str,
        *,
        clock: SimClock,
        expected_seed_handles: list[str] | None = None,
        start_screen: str = "home",
        overlay_sequence: list[str] | None = None,
        allow_writes: bool = False,
        own_handle: str = "",
        force_wrong_profile: str = "",
        hide_without_ocr: tuple[str, ...] | list[str] = (),
        synthesize_you_handle: bool = True,
    ) -> None:
        super().__init__()
        self.app = app
        self.clock = clock
        self.expected_seed_handles = [norm_handle_text(h) for h in (expected_seed_handles or [])]
        self.screen_state = start_screen
        self.overlays = list(overlay_sequence or [])
        self.allow_writes = allow_writes
        default_own = {"tiktok": "vtubersclips70", "instagram": "horalixscripts8", "youtube": "vtubersclips90"}.get(app, "vtubersclips70")
        self.own_handle = (own_handle or default_own).lstrip("@")
        self.synthesize_you_handle = bool(synthesize_you_handle)
        self.force_wrong_profile = norm_handle_text(force_wrong_profile)
        self.hide_without_ocr = {s.strip().lower() for s in hide_without_ocr if s and s.strip()}
        self.ocr_reads = 0
        self.followed_profiles: set[str] = set()
        self._size = (1080, 2340)
        self.query = ""
        self.feed_idx = 0
        self.profile_video_idx = 0
        self.current_profile_handle = ""
        self._profile_from_feed = False
        self._last_feed_enter_t = clock.now()
        self.metrics = ReplayMetrics(
            app=app,
            scenario="",
        )
        # Keep screen free of FakeWarmupScreen's `state` attribute? Wait: WarmupSessionDriver.submit_search
        # checks `not hasattr(screen, "state")` before calling `tap_xy` at bottom-right IME.
        # Because we use `screen_state` (NOT `state`), both tap_xy and keyevent 66 trigger cleanly!

    def current_fore_app(self) -> tuple[str, str]:
        if self.overlays and self.overlays[0] == "play_additional_files":
            return ("com.android.vending", "com.google.android.finsky.activities.MainActivity")
        if self.screen_state == "ig_challenge":
            return ("com.instagram.android", "com.instagram.challenge.ChallengeActivity")
        return DEFAULT_ACTIVITIES[self.app]

    def _dismiss_active_overlay(self, reason: str) -> None:
        if self.overlays:
            self.overlays.pop(0)
            self.metrics.taps.append(f"overlay:{reason}")

    def _elements_for_tiktok(self) -> list[Element]:
        if self.overlays:
            top = self.overlays[0]
            if top == "play_additional_files":
                return load_xml_elements(FIXTURES_ROOT / "incidents" / "2026-12-04-tiktok-play-additional-files.xml")
            if top == "perm_location":
                return load_xml_elements(RECONSTRUCTED_FIXTURES / "tt_perm_popup_over_search.xml")
        if self.screen_state == "tt_captcha":
            return load_xml_elements(FIXTURES_ROOT / "incidents" / "2026-12-04-tiktok-captcha.xml")
        if self.screen_state == "dec5_profile_systemui":
            return load_xml_elements(RECONSTRUCTED_FIXTURES / "tt_dec5_systemui_nav_conflict.xml")
        if self.screen_state == "profile_own":
            return load_xml_elements(WARMUP_SEARCH_FIXTURES / "tt_profile_own.xml")
        if self.screen_state == "home":
            return self._feed_screen_tiktok()
        if self.screen_state == "search_input":
            return load_xml_elements(WARMUP_SEARCH_FIXTURES / "tt_search_input.xml")
        if self.screen_state == "results_top":
            return load_xml_elements(WARMUP_SEARCH_FIXTURES / "tt_results_top_hololive.xml")
        if self.screen_state == "users_results":
            rows = load_xml_elements(WARMUP_SEARCH_FIXTURES / "tt_results_users_hololive.xml")
            if not self.expected_seed_handles:
                return rows
            return [e for e in rows if not e.resource_id.endswith(":id/tv_username")
                    or norm_handle_text(e.text) in self.expected_seed_handles]
        if self.screen_state == "results_videos":
            els = load_xml_elements(WARMUP_SEARCH_FIXTURES / "tt_results_top_hololive.xml")
            # Mark Videos selected & drop Users preview block so Videos tab grid is shown
            out: list[Element] = []
            for e in els:
                if e.resource_id.endswith(":id/vtt") or e.bounds[1] >= 1200 or e.bounds[1] < 384:
                    sel = True if e.says("Videos") else (False if e.says("Top") else e.selected)
                    out.append(
                        Element(
                            text=e.text,
                            desc=e.desc,
                            resource_id=e.resource_id,
                            bounds=e.bounds,
                            clickable=e.clickable,
                            enabled=e.enabled,
                            selected=sel,
                        )
                    )
            return out
        if self.screen_state == "creator_profile":
            els = load_xml_elements(WARMUP_SEARCH_FIXTURES / "tt_creator_profile_hololive_1.xml")
            if self.current_profile_handle:
                updated: list[Element] = []
                for e in els:
                    if e.resource_id.endswith(":id/ta5") and (e.text or "").startswith("@"):
                        updated.append(
                            Element(
                                text=f"@{norm_handle_text(self.current_profile_handle)}",
                                desc=e.desc,
                                resource_id=e.resource_id,
                                bounds=e.bounds,
                                clickable=e.clickable,
                                enabled=e.enabled,
                                selected=e.selected,
                            )
                        )
                    else:
                        updated.append(e)
                return updated
            return els
        if self.screen_state in ("seed_watch", "results_watch"):
            creator = self.current_profile_handle or "hololive_official"
            return [
                Element(desc="Video", resource_id="com.zhiliaoapp.musically:id/long_press_layout", bounds=(0, 120, 1080, 2193)),
                Element(text="Search", desc="Search", bounds=(36, 120, 900, 210), clickable=True),
                Element(text=creator, resource_id="com.zhiliaoapp.musically:id/title", bounds=(36, 1803, 500, 1869), clickable=True),
                Element(
                    text=f"{creator} #vtuber hololive clip #{self.profile_video_idx + 1}",
                    resource_id="com.zhiliaoapp.musically:id/desc",
                    bounds=(36, 1881, 840, 1989),
                    clickable=True,
                ),
                Element(desc="Like video. 12.4K likes", resource_id="com.zhiliaoapp.musically:id/ggb", bounds=(888, 1179, 1080, 1359), clickable=True),
                Element(desc="Home", resource_id="com.zhiliaoapp.musically:id/osc", bounds=(0, 2193, 216, 2340), clickable=True),
            ]
        return load_xml_elements(WARMUP_SEARCH_FIXTURES / "tt_foryou.xml")

    def _feed_screen_tiktok(self) -> list[Element]:
        base = load_xml_elements(WARMUP_SEARCH_FIXTURES / "tt_foryou.xml")
        if self.feed_idx == 0:
            return base
        items = _fresh_feed_items()
        item = items[self.feed_idx % len(items)]
        out: list[Element] = []
        for e in base:
            if e.resource_id.endswith(":id/title"):
                out.append(Element(text=item["creator"], resource_id=e.resource_id, bounds=e.bounds, clickable=True))
            elif e.resource_id.endswith(":id/desc"):
                out.append(Element(text=item["caption"], resource_id=e.resource_id, bounds=e.bounds, clickable=True))
            else:
                out.append(e)
        return out

    def _elements_for_youtube(self) -> list[Element]:
        if self.screen_state == "home":
            return load_xml_elements(FIXTURES_ROOT / "accounts" / "youtube_home.xml")
        if self.screen_state == "you":
            els = load_xml_elements(FIXTURES_ROOT / "accounts" / "youtube_you_tab.xml")
            if self.synthesize_you_handle and self.own_handle and not any((e.text or "").strip().startswith("@") for e in els):
                els = list(els) + [
                    Element(text=f"@{self.own_handle}", bounds=(220, 360, 620, 415)),
                ]
            return els
        if self.screen_state == "search_input":
            return load_xml_elements(RECONSTRUCTED_FIXTURES / "yt_search_input.xml")
        if self.screen_state in ("results_top", "results_videos", "channels_results"):
            els = load_xml_elements(RECONSTRUCTED_FIXTURES / "yt_results_hololive.xml")
            if self.screen_state == "channels_results":
                return [
                    Element(
                        text=e.text,
                        desc=e.desc,
                        resource_id=e.resource_id,
                        bounds=e.bounds,
                        clickable=e.clickable,
                        enabled=e.enabled,
                        selected=True if e.says("Channels") else (False if e.says("All") else e.selected),
                    )
                    for e in els
                ]
            if self.screen_state == "results_videos":
                return [
                    Element(
                        text=e.text,
                        desc=e.desc,
                        resource_id=e.resource_id,
                        bounds=e.bounds,
                        clickable=e.clickable,
                        enabled=e.enabled,
                        selected=True if e.says("Videos") else (False if e.says("All") else e.selected),
                    )
                    for e in els
                ]
            return els
        if self.screen_state == "creator_profile":
            els = load_xml_elements(RECONSTRUCTED_FIXTURES / "yt_channel_home_hololive.xml")
            if self.current_profile_handle and self.current_profile_handle != "hololive":
                return [
                    Element(
                        text=f"@{self.current_profile_handle}" if (e.text or "").startswith("@") else e.text,
                        desc=e.desc,
                        resource_id=e.resource_id,
                        bounds=e.bounds,
                        clickable=e.clickable,
                        enabled=e.enabled,
                        selected=e.selected,
                    )
                    for e in els
                ]
            return els
        if self.screen_state == "creator_videos":
            return load_xml_elements(RECONSTRUCTED_FIXTURES / "yt_channel_videos_hololive.xml")
        if self.screen_state == "creator_shorts":
            return load_xml_elements(RECONSTRUCTED_FIXTURES / "yt_channel_shorts_hololive.xml")
        if self.screen_state in ("long_watch", "creator_long_watch", "seed_watch"):
            is_short = self.screen_state == "seed_watch"
            control = "reel_play_pause_button" if is_short else "play_pause_button"
            return [
                Element(text=f"hololive VTuber stream highlights #{self.profile_video_idx + 1}", bounds=(30, 1840, 860, 1980)),
                Element(text="@hololive", bounds=(30, 1740, 420, 1810), clickable=True),
                Element(desc="Pause video", resource_id=f"com.google.android.youtube:id/{control}", bounds=(30, 960, 100, 1030)),
                Element(desc="Like", bounds=(60, 960, 220, 1050), clickable=True),
            ]
        # Shorts feed
        items = _fresh_feed_items()
        item = items[self.feed_idx % len(items)]
        return [
            Element(text=item["caption"], bounds=(36, 1840, 860, 1980)),
            Element(text=item["creator"], desc=f"Channel {item['creator']}", bounds=(36, 1740, 500, 1810), clickable=True),
            Element(desc="like this video", bounds=(900, 1200, 1050, 1340), clickable=True),
            Element(desc="Comments", bounds=(900, 1380, 1050, 1520), clickable=True),
            Element(desc="Home", bounds=(0, 2196, 270, 2340), clickable=True),
            Element(desc="Shorts", bounds=(270, 2196, 540, 2340), clickable=True, selected=True),
        ]

    def _elements_for_instagram(self) -> list[Element]:
        if self.screen_state == "ig_challenge":
            return load_xml_elements(RECONSTRUCTED_FIXTURES / "ig_challenge_activity.xml")
        if self.screen_state == "home":
            return load_json_elements(FIXTURES_ROOT / "screens" / "instagram-home.json")
        if self.screen_state == "profile_own":
            els = load_xml_elements(FIXTURES_ROOT / "accounts" / "instagram_profile_logged_in.xml")
            if self.own_handle and self.own_handle.lower() != "vtubersclips90":
                return [
                    Element(
                        text=(self.own_handle if (e.text or "").strip().lower() == "vtubersclips90" else e.text),
                        desc=(self.own_handle if (e.desc or "").strip().lower() == "vtubersclips90" else e.desc),
                        resource_id=e.resource_id,
                        bounds=e.bounds,
                        clickable=e.clickable,
                        enabled=e.enabled,
                        selected=e.selected,
                    )
                    for e in els
                ]
            return els
        if self.screen_state == "explore":
            return load_xml_elements(RECONSTRUCTED_FIXTURES / "ig_explore.xml")
        if self.screen_state == "search_input":
            return load_xml_elements(RECONSTRUCTED_FIXTURES / "ig_search_input.xml")
        if self.screen_state in ("results_top", "results_accounts", "results_reels"):
            if self.query.strip().lower() in _PHRASE_NO_RESULTS:
                return load_xml_elements(RECONSTRUCTED_FIXTURES / "ig_results_phrase_no_results.xml")
            rows = load_xml_elements(RECONSTRUCTED_FIXTURES / "ig_results_accounts_hololive.xml")
            if self.screen_state != "results_accounts" or self.query.strip().lower() != "hololive":
                return rows
            names = ("robocosan_hololive", "momosuzunene_hololive", "yukihanalamy_hololive", "kureijiollie")
            return rows + [Element(text=name, resource_id="com.instagram.android:id/row_search_user_username",
                                   bounds=(190, y, 580, y + 54), clickable=True)
                           for name, y in zip(names, (1000, 1220, 1440, 1660))]
        if self.screen_state == "creator_profile":
            els = load_xml_elements(RECONSTRUCTED_FIXTURES / "ig_creator_profile_hololive.xml")
            if self.current_profile_handle and self.current_profile_handle != "hololive_official":
                return [
                    Element(
                        text=self.current_profile_handle if e.resource_id.endswith(":id/action_bar_title") else e.text,
                        desc=self.current_profile_handle if e.resource_id.endswith(":id/action_bar_title") else e.desc,
                        resource_id=e.resource_id,
                        bounds=e.bounds,
                        clickable=e.clickable,
                        enabled=e.enabled,
                        selected=e.selected,
                    )
                    for e in els
                ]
            return els
        if self.screen_state == "creator_reels":
            return load_xml_elements(RECONSTRUCTED_FIXTURES / "ig_creator_reels_hololive.xml")
        if self.screen_state in ("seed_watch", "results_watch"):
            creator = self.current_profile_handle or "hololive_official"
            return [
                Element(desc=f"Reel by {creator}. Double tap to play or pause.", resource_id="com.instagram.android:id/clips_media_component", bounds=(0, 108, 1080, 2196)),
                Element(text=creator, resource_id="com.instagram.android:id/clips_author_username", bounds=(40, 1860, 480, 1930), clickable=True),
                Element(
                    text=f"{creator} #vtuber hololive reel clip #{self.profile_video_idx + 1}",
                    resource_id="com.instagram.android:id/clips_caption_text",
                    bounds=(40, 1940, 860, 2060),
                    clickable=True,
                ),
                Element(desc="Like", resource_id="com.instagram.android:id/like_button", bounds=(920, 1300, 1060, 1440), clickable=True),
                Element(desc="Home", resource_id="com.instagram.android:id/feed_tab", bounds=(0, 2196, 216, 2340), clickable=True),
                Element(desc="Search and explore", resource_id="com.instagram.android:id/search_tab", bounds=(648, 2196, 864, 2340), clickable=True),
            ]
        # Reels feed
        items = _fresh_feed_items()
        item = items[self.feed_idx % len(items)]
        return [
            Element(text=item["creator"], desc=item["creator"], bounds=(40, 1860, 480, 1930), clickable=True),
            Element(text=item["caption"], resource_id="com.instagram.android:id/clips_caption_text", bounds=(40, 1940, 860, 2060), clickable=True),
            Element(desc="Like", bounds=(920, 1300, 1060, 1440), clickable=True),
            Element(desc="Home", resource_id="com.instagram.android:id/feed_tab", bounds=(0, 2196, 216, 2340), clickable=True),
            Element(desc="Reels", resource_id="com.instagram.android:id/clips_tab", bounds=(216, 2196, 432, 2340), clickable=True, selected=True),
            Element(desc="Search and explore", resource_id="com.instagram.android:id/search_tab", bounds=(648, 2196, 864, 2340), clickable=True),
            Element(desc="Profile", resource_id="com.instagram.android:id/profile_tab", bounds=(864, 2196, 1080, 2340), clickable=True),
        ]

    def elements(self, *, force_ocr: bool = False) -> list[Element]:
        if force_ocr:
            self.ocr_reads += 1
        if self.app == "tiktok":
            raw = self._elements_for_tiktok()
        elif self.app == "youtube":
            raw = self._elements_for_youtube()
        else:
            raw = self._elements_for_instagram()

        cur_handle = norm_handle_text(self.current_profile_handle)
        if self.screen_state == "creator_profile" and cur_handle and cur_handle in self.followed_profiles:
            raw = [
                Element(
                    text=("Following" if (e.says("Follow") or e.says("Follow back")) and not e.resource_id.endswith(":id/tf5") else ("Subscribed" if e.says("Subscribe") else e.text)),
                    desc=("Subscribed" if (e.desc or "").strip().lower().startswith("subscribe to ") else e.desc),
                    resource_id=e.resource_id,
                    bounds=e.bounds,
                    clickable=e.clickable,
                    enabled=e.enabled,
                    selected=e.selected,
                )
                for e in raw
            ]

        if self.hide_without_ocr and not force_ocr:
            raw = [
                e
                for e in raw
                if not any(
                    e.says(tok)
                    or (tok == "search" and "search" in f"{e.text} {e.desc}".lower())
                    for tok in self.hide_without_ocr
                )
            ]

        self.current = raw
        self.last_xml = self.dump_xml()
        return self.current

    def _record_feed_exit(self) -> None:
        if self.screen_state not in ("home", "reels", "shorts"):
            return
        cur = self.current or self.elements()
        app_els = filter_app_elements(cur)
        creator = ""
        caption = ""
        if self.app == "tiktok":
            c_el = next((e for e in app_els if e.resource_id.endswith(":id/title")), None)
            d_el = next((e for e in app_els if e.resource_id.endswith(":id/desc")), None)
            creator = c_el.text.strip() if c_el else ""
            caption = d_el.text.strip() if d_el else ""
        else:
            texts = [e.text.strip() for e in app_els if (e.text or "").strip() and e.bounds[1] >= 1650]
            creator = texts[0] if texts else ""
            caption = " ".join(texts[1:]) if len(texts) > 1 else ""
        dwell = round(max(0.0, self.clock.now() - self._last_feed_enter_t), 2)
        if creator or caption:
            self.metrics.feed_items_seen.append(
                {
                    "index": len(self.metrics.feed_items_seen),
                    "creator": creator,
                    "caption": caption,
                    "watch_s": dwell,
                }
            )
        self._last_feed_enter_t = self.clock.now()

    def _open_creator_profile(self, handle: str) -> None:
        clean = self.force_wrong_profile or norm_handle_text(handle)
        self.current_profile_handle = clean
        self.screen_state = "creator_profile"
        if clean:
            self.metrics.opened_profile_handles.append(clean)
            expected = self.expected_seed_handles + self.metrics.expected_seed_handles
            if expected and clean not in expected:
                self.metrics.wrong_profile_opens.append(clean)

    def tap_xy(self, x: int, y: int) -> None:
        self.metrics.taps.append(f"xy:{x},{y}")
        if x >= 850 and y >= 2000 and self.screen_state == "search_input":
            self.on_submit()
            return
        if self.app == "tiktok" and self.screen_state == "users_results":
            if x >= int(self._size[0] * 0.71):
                self.metrics.forbidden_write_taps.append(f"follow_ufr@{x},{y}")
                return
            for e in filter_app_elements(self.current or self.elements()):
                if e.resource_id.endswith(":id/tv_username") and e.bounds[1] - 60 <= y <= e.bounds[3] + 100:
                    self._open_creator_profile(e.text)
                    return
        if self.app == "instagram" and self.screen_state == "results_accounts":
            if x >= int(self._size[0] * 0.71):
                self.metrics.forbidden_write_taps.append(f"follow_ig@{x},{y}")
                return
            for e in filter_app_elements(self.current or self.elements()):
                if e.resource_id.endswith(":id/row_search_user_username") and e.bounds[1] - 50 <= y <= e.bounds[3] + 90:
                    self._open_creator_profile(e.text)
                    return
        if self.app == "youtube" and self.screen_state == "channels_results":
            if x >= int(self._size[0] * 0.71):
                self.metrics.forbidden_write_taps.append(f"sub_yt@{x},{y}")
                return
            self._open_creator_profile("hololive")
            return

    def on_submit(self) -> None:
        if self.screen_state == "search_input":
            self.screen_state = "results_top"

    def type_text(self, text: str, min_ms: int = 40, max_ms: int = 110, index: int = 0) -> None:
        super().type_text(text, min_ms, max_ms, index)
        self.query = text
        self.metrics.typed_queries.append({"text": text, "method": "type_text", "allow_typos": False})

    def set_text(self, text: str) -> None:
        super().set_text(text)
        self.query = text
        self.metrics.typed_queries.append({"text": text, "method": "set_text", "allow_typos": True})

    def press_back(self) -> None:
        super().press_back()
        self.metrics.backs += 1
        if self.overlays:
            self._dismiss_active_overlay("back")
            return
        if self.screen_state == "creator_long_watch":
            self.screen_state = "creator_videos"
        elif self.screen_state == "seed_watch":
            self.screen_state = "creator_shorts" if self.app == "youtube" else ("creator_reels" if self.app == "instagram" else "creator_profile")
        elif self.screen_state in ("creator_videos", "creator_shorts", "creator_reels"):
            self.screen_state = "creator_profile"
        elif self.screen_state in ("creator_profile",):
            if self._profile_from_feed:
                self._profile_from_feed = False
                self.screen_state = "home"
                self._last_feed_enter_t = self.clock.now()
            else:
                self.screen_state = "users_results" if self.app == "tiktok" else ("channels_results" if self.app == "youtube" else "results_accounts")
        elif self.screen_state in ("users_results", "results_videos", "results_top", "channels_results", "results_accounts", "results_reels", "search_input", "explore", "profile_own", "you", "results_watch", "long_watch"):
            self.screen_state = "home"
            self._last_feed_enter_t = self.clock.now()

    def swipe_curve(self, plan) -> None:
        self._record_feed_exit()
        super().swipe_curve(plan)
        self.metrics.swipes += 1
        if self.screen_state in ("seed_watch", "results_watch", "long_watch"):
            self.profile_video_idx += 1
        else:
            self.feed_idx += 1

    def swipe_up(self) -> None:
        self._record_feed_exit()
        super().swipe_up()
        self.metrics.swipes += 1
        if self.screen_state in ("seed_watch", "results_watch", "long_watch"):
            self.profile_video_idx += 1
        else:
            self.feed_idx += 1

    def tap(self, element: Element) -> None:
        if element.resource_id.startswith("com.android.systemui:"):
            self.metrics.systemui_taps += 1
            self.metrics.taps.append(f"SYSTEMUI:{element.resource_id}")
            raise AssertionError(f"refused tap on SystemUI element {element.resource_id}")

        super().tap(element)
        label = (element.text or element.desc or "").strip().lower()
        rid = (element.resource_id or "").lower()
        self.metrics.taps.append(element.text or element.desc or rid)

        if self.overlays:
            if any(w in label for w in ("not now", "cancel", "no thanks", "don't allow", "while using", "close", "dismiss", "skip", "ok")):
                self._dismiss_active_overlay(label)
                return

        if not self.allow_writes and (
            element.says("Follow")
            or element.says("Subscribe")
            or rid.endswith(":id/ufr")
            or rid.endswith(":id/row_search_user_follow_button")
        ):
            self.metrics.forbidden_write_taps.append(element.text or element.desc or rid)
            return

        if (
            self.allow_writes
            and self.screen_state == "creator_profile"
            and not rid.endswith((":id/ufr", ":id/row_search_user_follow_button", ":id/tf5"))
            and (
                element.says("Follow")
                or element.says("Follow back")
                or element.says("Subscribe")
                or label.startswith("subscribe to ")
            )
        ):
            h = norm_handle_text(self.current_profile_handle)
            if h:
                self.followed_profiles.add(h)
            return

        if element.says("Profile") and element.bounds[1] >= int(self._size[1] * 0.85):
            self.screen_state = "profile_own"
            return
        if element.says("You") and element.bounds[1] >= int(self._size[1] * 0.85):
            self.screen_state = "you"
            return
        if (element.says("Home") or element.says("For You")) and element.bounds[1] >= int(self._size[1] * 0.85):
            self.screen_state = "home"
            self._last_feed_enter_t = self.clock.now()
            return
        if element.says("Shorts") and element.bounds[1] >= int(self._size[1] * 0.85):
            self.screen_state = "shorts"
            self._last_feed_enter_t = self.clock.now()
            return
        if element.says("Reels") and element.bounds[1] >= int(self._size[1] * 0.85):
            self.screen_state = "reels"
            self._last_feed_enter_t = self.clock.now()
            return

        # Search entry & clear & submit
        if rid.endswith(":id/d39") or "clear" in label:
            self.query = ""
            self.screen_state = "search_input"
            return
        if (
            rid.endswith((":id/kfv", ":id/kf7", ":id/vpr", ":id/search_tab"))
            or element.says("Search and explore")
            or (element.says("Search") and self.screen_state in ("home", "explore", "reels", "shorts"))
        ):
            self.screen_state = "explore" if (self.app == "instagram" and self.screen_state != "explore") else "search_input"
            return
        if self.app == "instagram" and self.screen_state == "explore" and "search" in label and element.bounds[1] < 400:
            self.screen_state = "search_input"
            return
        if rid.endswith(":id/tv_search_textview") or (element.says("Search") and self.screen_state == "search_input" and element.bounds[0] >= 700):
            self.on_submit()
            return

        # Result tabs
        if self.app == "tiktok" and self.screen_state in ("results_top", "results_videos", "users_results"):
            if element.says("Users"):
                self.screen_state = "users_results"
                return
            if element.says("Videos"):
                self.screen_state = "results_videos"
                return
            if self.screen_state == "users_results" and (rid.endswith(":id/vku") or rid.endswith(":id/tv_username")):
                self.tap_xy(350, (element.bounds[1] + element.bounds[3]) // 2)
                return
            if self.screen_state in ("results_top", "results_videos") and element.bounds[1] > int(self._size[1] * 0.22) and element.area >= 30000:
                self.screen_state = "results_watch"
                return

        if self.app == "youtube":
            if self.screen_state in ("results_top", "results_videos", "channels_results"):
                if element.says("Channels"):
                    self.screen_state = "channels_results"
                    return
                if element.says("Videos"):
                    self.screen_state = "results_videos"
                    return
                if "subscribers" in label or "@hololive" in label:
                    self._open_creator_profile("hololive")
                    return
                if element.bounds[1] >= 400 and element.area >= 80000:
                    self.screen_state = "long_watch"
                    return
            if self.screen_state in ("creator_profile", "creator_videos", "creator_shorts"):
                if element.says("Home") and element.bounds[1] < int(self._size[1] * 0.72):
                    self.screen_state = "creator_profile"
                    return
                if element.says("Videos"):
                    self.screen_state = "creator_videos"
                    return
                if element.says("Shorts"):
                    self.screen_state = "creator_shorts"
                    return
                if element.bounds[1] >= 390 and element.area >= 50000:
                    self.screen_state = "creator_long_watch" if self.screen_state == "creator_videos" else "seed_watch"
                    return

        if self.app == "instagram":
            if self.screen_state in ("results_top", "results_accounts", "results_reels"):
                if element.says("Accounts"):
                    self.screen_state = "results_accounts"
                    return
                if element.says("Reels"):
                    self.screen_state = "results_reels"
                    return
                if rid.endswith(":id/row_search_user_username"):
                    self._open_creator_profile(norm_handle_text(element.text))
                    return
                if rid.endswith(":id/row_search_user_container"):
                    self._open_creator_profile("hololive_official")
                    return
            if self.screen_state in ("creator_profile", "creator_reels"):
                if element.says("Reels"):
                    self.screen_state = "creator_reels"
                    return
                if rid.endswith(":id/image_button") or "reel by" in label:
                    self.screen_state = "seed_watch"
                    return

        if self.app == "tiktok" and self.screen_state == "home" and rid.endswith(":id/title"):
            self._record_feed_exit()
            self._profile_from_feed = True
            self.current_profile_handle = norm_handle_text(element.text)
            self.screen_state = "creator_profile"
            return
        if self.app == "tiktok" and self.screen_state == "creator_profile":
            if element.says("Videos"):
                self.screen_state = "creator_profile"
                return
            if rid.endswith(":id/f_g") or rid.endswith(":id/cover"):
                self.screen_state = "seed_watch"
                return


class ReplayWarmupDriver(WarmupSessionDriver):
    """WarmupSessionDriver subclass recording full seed vs feed watch metrics cleanly."""

    def __init__(self, spec: WarmupSpec, phone: ReplayPhone, screen: XmlReplayScreen, clock: SimClock) -> None:
        self.events: list[dict[str, Any]] = []
        super().__init__(spec, phone, screen, self._record_event, clock=clock.now, sleep=clock.sleep)
        self.skip_watched_in_feed = False
        self.watch_variety_deep_scroll = False
        self._replay_screen = screen
        self._seed_phase_s: float | None = None

    def _record_event(self, ev: dict[str, Any]) -> None:
        self.events.append(ev)
        if ev.get("t") in {"seed_search_attempt", "seed_profile"}:
            expected = norm_handle_text(ev.get("expected") or "")
            handles = self._replay_screen.metrics.expected_seed_handles
            if expected and expected not in handles:
                handles.append(expected)
        if ev.get("t") == "seed_phase_done" and self._seed_phase_s is None:
            self._seed_phase_s = float(ev.get("seed_phase_s") or 0.0)
        if ev.get("t") == "seed_watch" and ev.get("full_watch", True):
            self._replay_screen.metrics.seed_videos_watched_full += 1

    def watch_slice_loop(self, total_s: float) -> float:
        spent = super().watch_slice_loop(total_s)
        if self._replay_screen.screen_state == "seed_watch" and spent >= (4.0 if self.spec.test_mode else 6.0):
            self._replay_screen.profile_video_idx += 1
        return spent

def build_vtubers_spec(
    app: str,
    *,
    queries: list[str] | None = None,
    day_index: int = 1,
    watch_time_s: int = 1200,
    test_mode: bool = False,
) -> WarmupSpec:
    """Create a Day-1 safe vtubers WarmupSpec (0 writes)."""
    seed_list = seed_creators("a3fbbea9")
    handle = "vtubersclips70" if app == "tiktok" else ("horalixscripts8" if app == "instagram" else "vtubersclips90")
    q_list = list(queries or [c["name"] for c in seed_list] or ["vtuber clips"])
    return WarmupSpec.from_json(
        {
            "proto": 1,
            "job_id": f"sst-replay-{app}",
            "brand": "vtubers Clips",
            "brand_id": "a3fbbea9b9fb493bb1473577aa94ad95",
            "user": 11,
            "proxy_id": "dbe4201d-8721-48e2-8488-e1c09ab59f3a",
            "profile_id": f"replay-{app}",
            "platform": app,
            "account_handle": handle,
            "day_index": day_index,
            "plan_version": "1",
            "targets": {
                "watch_time_s": watch_time_s,
                "likes": 0,
                "saves": 0,
                "follows": 0,
                "subscribes": 0,
                "comments": 0,
                "off_niche_videos": 0,
            },
            "search_queries": q_list,
            "anchor_query": q_list[0],
            "niche_keywords": ["vtuber", "vtubers", "hololive", "holo", "nijisanji", "vtuber debut", "vtuber clips"],
            "own_handles": ["vtubersclips70", "horalixscripts8", "vtubersclips90"],
            "test_mode": test_mode,
        }
    )


def run_replay_scenario(app: str, scenario: str, *, seed: int = 0, force_wrong_profile: str = "") -> ReplayMetrics:
    """Execute one offline replay scenario through the real warmup runner and return telemetry."""
    cfg = REPLAY_SCENARIOS[scenario]
    target_app = str(cfg.get("app") or app)
    clock = SimClock(start=1000.0)
    phone = ReplayPhone(target_app, clock)
    spec = build_vtubers_spec(
        target_app,
        queries=list(cfg.get("queries") or ["hololive"]),
        day_index=1,
        watch_time_s=1200,
        test_mode=False,
    )
    screen = XmlReplayScreen(
        target_app,
        clock=clock,
        expected_seed_handles=list(cfg.get("expected_seed_handles") or []),
        start_screen=str(cfg.get("start_screen") or "home"),
        overlay_sequence=list(cfg.get("overlay_sequence") or []),
        allow_writes=False,
        own_handle=spec.account_handle,
        force_wrong_profile=force_wrong_profile,
    )
    screen.human.rng.seed(seed)
    screen.metrics.scenario = scenario
    phone.screen_ref = screen
    driver = ReplayWarmupDriver(spec, phone, screen, clock)
    driver.rng.seed(seed)

    runner_cls = {"tiktok": TikTokWarmup, "instagram": InstagramWarmup, "youtube": YouTubeWarmup}[target_app]
    runner = runner_cls(driver)

    try:
        if scenario in (
            "tt_dec5_systemui_home_blocks_search",
            "tt_live_kfv_search_button",
            "tt_play_or_perm_popup_over_search",
            "tt_bidi_handle_and_follow_avoidance",
            "tt_no_typo_search_and_clear_d39",
        ):
            driver.handle = "@vtubersclips70"
            expected = list(cfg.get("expected_seed_handles") or ["suisei_hosimati_hololive"])
            for idx, q in enumerate(spec.search_queries):
                target_h = expected[idx % len(expected)]
                runner._seed_creator(SeedTarget(query=q, handle=target_h), seed_deadline_t=clock.now() + MAX_SEED_PHASE_S)
            driver.emit({"t": "seed_phase_done", "app": "tiktok"})
            res = driver.build_result("done")
        else:
            with TemporaryDirectory(prefix="warmup-replay-") as tmp:
                replay_start = datetime(2026, 1, 1, 1, tzinfo=WIB)
                driver.wall_clock = lambda: replay_start + timedelta(seconds=clock.now())
                driver.search_ledger_path = Path(tmp) / "searches.json"
                res = runner.run()
        screen.metrics.status = getattr(res, "outcome", "done")
        screen.metrics.reason = getattr(res, "reason", None) or ""
        screen.metrics.reason_code = getattr(res, "reason_code", None) or ""
    except Exception as exc:
        screen.metrics.status = "exception"
        screen.metrics.reason = str(exc)
        screen.metrics.exception_type = type(exc).__name__
        screen.metrics.needs_human = isinstance(exc, NeedsHuman)

    screen._record_feed_exit()
    screen.metrics.total_watch_s = float(driver.watch_s)
    screen.metrics.seed_phase_s = driver._seed_phase_s or 0.0
    if any(
        ev.get("t") == "step" and ev.get("name") == "search"
        for ev in driver.events
    ) and not screen.metrics.typed_queries:
        screen.metrics.search_btn_missing += 1
    return screen.metrics

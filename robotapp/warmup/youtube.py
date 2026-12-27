"""Native Android YouTube warmup flow (Search + Long-form + Shorts) reusing Humanizer."""

from __future__ import annotations

import inspect
import logging
import os
import re
import sys
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path
from typing import Any

from ..account_guard import preflight_warmup_account, verify_warmup_account
from ..adb import AdbLinkLostError, AdbPhone
from ..errors import AbortPost, NeedsHuman, NonRecoverableStop, RobotError
from ..journal import Journal
from ..post.base import keyboard_visible
from ..post.youtube import HOME, YOUTUBE, YouTubePoster
from ..ui import Element, find, find_exact
from ..window import LockHeld, OutsideWindow
from . import creators
from .base import SessionCutoff, WarmupResult, WarmupSessionDriver, _is_fatal_stop, comment_appears_in_sheet, filter_app_elements, is_already_liked, is_safe_warmup_target
from .creators import platform_seed_allowlist
from .feed_enrich import enrich_feed_niche
from .first_post import S11_GATE_REPAIRS_ENV
from .niche_extract import extract_niche_signals, merge_niche_signals
from .plan import (
    AVG_FEED_ITEM_S,
    action_probability,
    is_own_account,
    niche_match,
    norm_handle,
    parse_duration_s,
    plan_item_watch,
    plan_long_watch_s,
    should_read_comments,
    stable_target_id,
)
from .profile_setup import setup_youtube_profile
from .search_stream import GridTile, SearchStreamDrift, run_search_stream, video_grid
from .seed_steer import (
    MAX_YT_SEED_PHASE_S,
    Nsf2VerifiedLoopState,
    SeedTarget,
    find_profile_follow_button,
    find_with_ocr_fallback,
    handles_equal,
    is_real_video_player,
    is_youtube_blank_litho_shorts_container,
    live_search_allowed,
    norm_handle_strict,
    nsf2_verified_watch_count,
    pick_seed_targets,
    recent_seeded_handles,
    record_seeded_handle,
    reserve_live_search,
    seed_watch_budget_s,
    verify_allowlisted_handle,
    strip_bidi,
)
from .watch_variety import (
    MAX_CONSECUTIVE_WATCHED_SKIPS,
    clean_youtube_watch_meta,
    niche_like_probability,
    open_youtube_channel_older_upload,
    plan_deep_scrolls,
    scroll_surface_deeper,
    select_diverse_candidates,
    should_visit_niche_profile,
)

log = logging.getLogger("robotapp")


def _is_youtube_fatal_stop(exc: BaseException) -> bool:
    """True when an exception is a hard safety, window, lock, link, or RobotError stop."""
    return _is_fatal_stop(exc) or isinstance(exc, (AbortPost, RobotError))

_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
TOP_BAR_MAX_Y = 400              # px on the 1080x2460 phone: the search field sits at y 100-230
SLOW_LOAD_READS = 20             # screen reads (about 2 s each) to wait for a page or a Short on a slow line
MAX_UNSEEDED_SKIPS = 15          # quick skips in a row before a session without a seed channel ends
_YT_HANDLE_RE = re.compile(r"(?<![A-Za-z0-9._%+-])@([A-Za-z0-9._-]{3,35})(?![A-Za-z0-9._-])")
_YT_SHORTS_HANDLE_RE = re.compile(r"(?:^|\s)(@(?=[\w.-]*[^\W_])[\w.-]+)")
_YT_CTA_WATERMARK_RE = re.compile(r"\b(?:subscribe|follow)\s+(?:to\s+)?@[\w.-]+\b", re.I)
_OCR_BRACKET_TRANS = str.maketrans({"【": "[", "】": "]", "「": "[", "」": "]", "『": "[", "』": "]", "（": "(", "）": ")"})


def _canonicalize_ocr_shorts_caption(caption: str) -> str:
    """Clean repeatable RapidOCR punctuation/spacing jitter on YouTube Shorts captions."""
    s = " ".join((caption or "").split())
    if not s:
        return ""
    s = s.translate(_OCR_BRACKET_TRANS)
    s = re.sub(r"\[{2,}", "[", s)
    s = re.sub(r"\]{2,}", "]", s)
    s = re.sub(r"([\[\(])\s+", r"\1", s)
    s = re.sub(r"\s+([\]\)])", r"\1", s)
    s = re.sub(r"(?<=[^\s\[\(])#", " #", s)
    s = re.sub(r"(?<=[^\s\[\(])@", " @", s)
    s = re.sub(r"\s+([!?])", r"\1", s)
    s = re.sub(r"[!?]{2,}", lambda m: "?!" if ("?" in m.group(0) and "!" in m.group(0)) else m.group(0), s)
    s = re.sub(r"[\s.…@|~·•#]+$", "", s)
    return " ".join(s.split())
_YT_STAT_COUNT_RE = re.compile(
    r"^(\d+(?:\.\d+)?[kmb]?)\s+(?:videos?|subscribers?|shorts?)\b",
    re.IGNORECASE,
)
_VIDEO_CARD_AD_RE = re.compile(
    r"\b(?:sponsored|install|download|paid partnership|advertisement|promoted)\b",
    re.IGNORECASE,
)
_VIDEO_CARD_ACTION_PREFIXES = (
    "action menu",
    "more options",
    "go to channel",
    "view channel",
    "subscribe",
    "download",
    "install",
    "sponsored",
    "share",
    "save",
    "remix",
    "like",
    "dislike",
    "comment",
)
_LITHO_OVERLAY_REJECT = frozenset({
    "apply",
    "search filters",
    "open with",
    "google play store",
    "palm store",
    "just once",
    "always",
    "sign in",
    "allow",
    "deny",
    "cancel",
    "dismiss",
    "action menu",
    "not interested",
    "report",
    "feedback",
    "settings",
    "download",
    "install",
})
_LITHO_AD_RE = re.compile(
    r"\b(?:sponsored|paid partnership|advertisement|promoted|install|download|shop now|buy now|visit advertiser|visit site|skip ad)\b"
    r"|#sponsore\b"
    r"|^ad(?:\s+\d+(?:\s+of\s+\d+)?)?$",
    re.IGNORECASE,
)
_NSF2_LONG_SESSION_TARGET_SHORTS = 10
_NSF2_LONG_SESSION_MAX_PHASE_S = 1800.0
_NSF2_LONG_SESSION_DRIFT_WINDOW = 5
_NSF2_LONG_SESSION_DRIFT_OFF = 3


def extract_youtube_handle(elements: list[Element], height: int = 2400) -> str | None:
    """Extract a YouTube ``@handle`` from header elements on You/Channel screens (ignoring emails)."""
    return next(_youtube_header_handles(elements, height), None)


def _strip_overlapping_stat_suffix(el: Element, handle: str, app_elements: list[Element]) -> str:
    """Strip a YouTube stat count merged into an OCR @handle when a sibling a11y box proves the overlap."""
    if el.resource_id != "vision:ocr":
        return handle
    el_left, el_top, el_right, el_bot = el.bounds
    el_h = el_bot - el_top
    if el_h <= 0:
        return handle
    handle_low = handle.lower()
    for other in app_elements:
        if other is el or other.resource_id == "vision:ocr":
            continue
        o_left, o_top, o_right, o_bot = other.bounds
        o_h = o_bot - o_top
        min_h = min(el_h, o_h)
        if min_h <= 0:
            continue
        v_overlap = min(el_bot, o_bot) - max(el_top, o_top)
        if v_overlap < 0.5 * min_h:
            continue
        if not (o_left > el_left and o_left < el_right and abs(o_right - el_right) <= 32):
            continue
        for raw in (other.text, other.desc):
            label = (raw or "").strip()
            match = _YT_STAT_COUNT_RE.match(label)
            if not match:
                continue
            count_tok = match.group(1)
            if handle_low.endswith(count_tok.lower()):
                stripped = handle[: len(handle) - len(count_tok)]
                if len(stripped) >= 3:
                    return stripped
    return handle


def _youtube_header_handles(elements: list[Element], height: int) -> Iterator[str]:
    app_elements = filter_app_elements(elements)
    for e in app_elements:
        if e.bounds[1] < 80 or e.bounds[1] > height * 0.60:
            continue
        for raw in (e.text, e.desc):
            txt = (raw or "").strip()
            if not txt or "@" not in txt:
                continue
            cleaned = _EMAIL_RE.sub("", txt)
            for match in _YT_HANDLE_RE.finditer(cleaned):
                handle = match.group(1)
                if not cleaned[match.end():].strip():
                    handle = _strip_overlapping_stat_suffix(e, handle, app_elements)
                yield f"@{handle}"


def _check_youtube_signin_block(elements: list[Element]) -> None:
    """Stop cleanly on YouTube sign-in error modal instead of tapping 'Sign In' or burning searches."""
    texts = [f"{e.text} {e.desc}".strip().lower() for e in filter_app_elements(elements) if (e.text or e.desc)]
    has_problem = any("problem signing in" in t for t in texts)
    has_signin_btn = any("sign in" in t for t in texts)
    if has_problem and has_signin_btn:
        raise NonRecoverableStop(
            "YouTube account sign-in error ('There was a problem signing in to your account'); human re-sign-in required",
            scope="brand",
            kind="logged_out",
        )


class YouTubeWarmup:
    """Native YouTube warmup: channel check -> Search + long-form watch -> Shorts feed."""

    def __init__(self, driver: WarmupSessionDriver, journal: Journal | None = None) -> None:
        self.driver = driver
        self._seed_attempted: set[str] = set()
        self._seeded = False
        self._seeded_handles: list[str] = []
        self._feed_channels: set[str] = set()
        self._nsf2_search_used = False
        self.spec = driver.spec
        self.phone = driver.phone
        self.screen = driver.screen
        self.package = YOUTUBE
        self.poster = YouTubePoster(
            self.phone,
            self.screen,
            journal,  # type: ignore[arg-type]
            self.spec.job_id,
            package=self.package,
            user=self.spec.user,
            emit=driver.emit,
            shots_dir=driver.shots_dir,
            ensure_vpn=driver.ensure_vpn,
        )

    def run(self) -> WarmupResult:
        spec = self.spec
        if (nh := self.driver.recovery_needs_human()):
            log.warning("%s warmup refused (recovery needs_human): %s", spec.platform, nh)
            return self.driver.build_result("needs_human", reason=nh, reason_code="needs_human")
        try:
            preflight_warmup_account(spec, emit=self.driver.emit)
            self.driver.emit({"t": "step", "job": spec.job_id, "name": "open app", "platform": "youtube"})
            self.poster._open()
            open_els = self.screen.elements()
            _check_youtube_signin_block(open_els)
            self.driver.check_environment(open_els)

            self.driver.emit({"t": "step", "job": spec.job_id, "name": "check channel", "platform": "youtube"})
            verify_warmup_account(self, return_to_feed=True)

            total_watch_s = float(spec.targets.get("watch_time_s") or 0)
            if (spec.profile_setup or {}).get("enabled") and not self.driver.recovery_writes_blocked():
                pre_s = 5.0 if spec.test_mode else self.driver.rng.uniform(20.0, 40.0)
                if total_watch_s > 0:
                    cap_pre = min(pre_s, max(3.0, total_watch_s * 0.05)) if spec.seed_and_steer else pre_s
                    self.driver.begin_item("unknown", mode="quick_skip" if spec.seed_and_steer else "watch")
                    self.driver.watch_slice_loop(min(cap_pre, total_watch_s))
                    self.driver.end_item()
                    self.driver.videos_seen += 1
                setup_youtube_profile(self.driver, self.poster)

            if total_watch_s <= 0:
                return self.driver.build_result("done")

            # Half Search + long-form watching, half Shorts feed (or seed-channel route first)
            has_plan_queries = (
                self.driver.search_plan.plan.source in ("bridge", "brand_file")
                and bool(self.driver.planned_queries(limit=1))
            )
            long_target_s = total_watch_s * 0.50 if (has_plan_queries or spec.anchor_query or spec.search_queries) else 0.0
            did_search = bool(spec.search_stream or spec.seed_and_steer or long_target_s > 0)
            if spec.search_stream:
                self._run_search_stream()
                if self.driver.watch_s < total_watch_s:
                    self._return_to_home()
            elif spec.seed_and_steer:
                self._run_seed_phase()
            elif long_target_s > 0:
                self._search_and_watch_long(long_target_s)

            if self.driver.watch_s < total_watch_s:
                if did_search:
                    from .first_post import refresh_feed_tab

                    refresh_feed_tab(self)
                self._shorts_loop(total_watch_s)

            return self.driver.build_result("done")
        except SessionCutoff as stop:
            log.info("youtube warmup ended early (%s): %s", stop.reason_code, stop)
            return self.driver.build_result("partial", reason=str(stop), reason_code=stop.reason_code)
        except (NeedsHuman, NonRecoverableStop, OutsideWindow, LockHeld, AdbLinkLostError):
            raise
        except Exception as exc:  # noqa: BLE001
            log.warning("youtube warmup failed: %s", exc)
            self.driver.shot("failed")
            return self.driver.build_result("failed", reason=str(exc))

    def _read_checked_elements(self) -> list[Element]:
        raw = self.screen.elements()
        self.driver.check_environment(raw)
        if getattr(self.driver, "recovered_focus", False):
            raw = self.screen.elements()
        return filter_app_elements(raw)

    def _call_open_channel_filter(
        self,
        res_els: list[Element],
        height: int,
        *,
        label: str | None = None,
        deadline: float | None = None,
    ) -> bool:
        kwargs: dict[str, Any] = {}
        if label is not None:
            kwargs["label"] = label
        if deadline is not None:
            params = inspect.signature(self._open_channel_filter).parameters
            if "deadline" in params or any(p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values()):
                kwargs["deadline"] = deadline
        return self._open_channel_filter(res_els, height, **kwargs)

    def _read_you_channel_and_handle(self, *, _restart_once: bool = True) -> tuple[str | None, str | None]:
        """Open You tab to read both display channel_name and @handle without leaving SystemUI active."""
        self.poster._open_you()
        height = self.screen.size()[1]
        elements: list[Element] = []
        channel: str | None = None
        yt_handle: str | None = None
        for attempt in range(6):
            elements = self.screen.elements()
            channel = self.poster._channel_in(elements, height)
            view_channels = [
                e
                for e in filter_app_elements(elements)
                if e.enabled and e.says("View channel") and e.bounds[1] < height * 0.60
            ]
            view_channel = next((e for e in view_channels if e.clickable), None)
            header_bottom = max((e.bounds[3] for e in view_channels), default=height * 0.30)
            yt_handle = extract_youtube_handle([e for e in elements if e.bounds[1] < header_bottom], height)
            if channel is not None or yt_handle is not None or view_channel is not None:
                break
            if self.poster._clear_dialog(elements):
                continue
            self.driver.sleep(5.0)
            if attempt in (1, 3):
                try:
                    self.poster._open_you()
                except RuntimeError as exc:
                    if _is_youtube_fatal_stop(exc):
                        raise
        want = norm_handle_strict(getattr(self.spec, "account_handle", "") or "")
        yt_handle_from_ocr = False
        if yt_handle is None and (channel is not None or view_channel is not None):
            if view_channel is not None and self.driver.safe_tap(view_channel):
                self.driver.sleep(1.5)
                current = filter_app_elements(self.screen.elements())
                if not any(e.says("View channel") for e in current):
                    try:
                        # Only trust the profile opened by the account's own View channel button.
                        # Never overwrite a confirmed accessibility handle with You-tab OCR (C-N5 / C12).
                        a11y_current = [e for e in current if e.resource_id != "vision:ocr"]
                        a11y_handle = (
                            extract_youtube_handle(a11y_current, height)
                            if any(e.says("Edit channel") for e in a11y_current)
                            else None
                        )
                        if a11y_handle is not None:
                            yt_handle = a11y_handle
                            yt_handle_from_ocr = False
                        else:
                            yt_handle, _, _used_ocr = self._with_optional_ocr(
                                lambda els: extract_youtube_handle(els, height)
                                if any(e.says("Edit channel") for e in current) else None,
                            )
                            yt_handle_from_ocr = bool(yt_handle) and bool(_used_ocr)
                    finally:
                        self.screen.press_back()
                        self.driver.sleep(1.0)
                    elements = self.screen.elements()
            ocr_near_miss = False
            if yt_handle is not None and yt_handle_from_ocr and want:
                got_norm = norm_handle_strict(yt_handle)
                if got_norm and got_norm != want:
                    from difflib import SequenceMatcher

                    ocr_near_miss = SequenceMatcher(None, got_norm, want).ratio() >= 0.75
            if yt_handle is None or ocr_near_miss:
                you_handle, _, _ = self._with_optional_ocr(
                    lambda els: extract_youtube_handle([e for e in els if e.bounds[1] < header_bottom], height),
                )
                if you_handle is not None and (
                    yt_handle is None or (want and norm_handle_strict(you_handle) == want)
                ):
                    yt_handle = you_handle
        home_tabs = [
            e
            for e in filter_app_elements(elements)
            if (e.desc or e.text or "").strip() == "Home" and e.bounds[1] > height * 0.85
        ]
        if home_tabs:
            self.driver.safe_tap(min(home_tabs, key=lambda e: e.bounds[1]))
            self.driver.sleep(2.0)
        else:
            self.poster._back_to_feed()
        if channel is None and yt_handle is None and _restart_once:
            # Live 2026-12-14: one early read of a half-loaded You tab raised a hard "logout" flag for a channel that
            # was signed in (the You tab showed it a minute later). A logout flag stops the profile and asks a human,
            # so look once more after a fresh app start before calling it logged out.
            log.warning("youtube: no account name on the You tab; restarting the app once before calling it logged out")
            try:
                self.poster._open()
            except Exception as exc:  # noqa: BLE001
                if _is_youtube_fatal_stop(exc):
                    raise
                log.info("youtube: restart before the second channel read failed (%s)", type(exc).__name__)
            return self._read_you_channel_and_handle(_restart_once=False)
        if channel is None and yt_handle is None:
            raise NonRecoverableStop("YouTube shows no account name (not signed in?)", scope="brand", kind="logged_out")
        return channel, yt_handle

    def _video_cards(self, elements: list[Element], width: int, height: int) -> list[Element]:
        sp_boxes = [
            e.bounds
            for e in elements
            if _VIDEO_CARD_AD_RE.search(f"{e.text} {e.desc}")
            and e.area >= (width * height) * 0.03
        ]
        child_skip = ("action menu", "more options", "go to channel", "subscribe")
        reject_words = ("sponsored", "view channel", "go to channel", "subscribe to", "latest videos")
        candidates: list[Element] = []
        for e in elements:
            if not (e.enabled and e.clickable and is_safe_warmup_target(e)):
                continue
            if not (height * 0.10 <= e.bounds[1] <= height * 0.86 and e.area >= (width * height) * 0.03):
                continue
            own_low = " ".join(f"{e.text} {e.desc}".strip().lower().split())
            if own_low.startswith(_VIDEO_CARD_ACTION_PREFIXES) or _VIDEO_CARD_AD_RE.search(own_low):
                continue
            if any(
                e.bounds[0] >= sb[0] - 8
                and e.bounds[2] <= sb[2] + 8
                and e.bounds[1] >= sb[1] - 8
                and e.bounds[3] <= sb[3] + 8
                for sb in sp_boxes
            ):
                continue
            children = [
                c for c in elements
                if c is not e
                and e.bounds[0] <= (c.bounds[0] + c.bounds[2]) * 0.5 <= e.bounds[2]
                and e.bounds[1] <= (c.bounds[1] + c.bounds[3]) * 0.5 <= e.bounds[3]
            ]
            if any(_VIDEO_CARD_AD_RE.search(f"{c.text} {c.desc}") for c in children):
                continue
            child_txt = " ".join(
                f"{c.text} {c.desc}".strip()
                for c in children
                if not any(s in f"{c.text} {c.desc}".lower() for s in child_skip)
            )
            label = f"{e.text} {e.desc} {child_txt}".strip()
            low = " ".join(label.lower().split())
            dur = parse_duration_s(label)
            if len(label) < 12 or dur is None or dur < 65.0:
                continue
            has_embedded_go_to_channel = (
                not own_low.startswith("go to channel")
                and (own_low.endswith("- play video") or low.endswith("- play video"))
                and bool(re.search(r" - go to channel(?:\s+[^-]+)? - ", low))
            )
            check_low = re.sub(r" - go to channel(?:\s+[^-]+)? - ", " - ", low) if has_embedded_go_to_channel else low
            if any(w in check_low for w in reject_words) or _VIDEO_CARD_AD_RE.search(check_low):
                continue
            candidates.append(e)
        # Drop any clickable nested action strictly enclosed inside a larger accepted video card.
        out: list[Element] = []
        for e in candidates:
            if any(
                other is not e
                and other.area > e.area
                and other.bounds[0] <= e.bounds[0]
                and other.bounds[1] <= e.bounds[1]
                and other.bounds[2] >= e.bounds[2]
                and other.bounds[3] >= e.bounds[3]
                for other in candidates
            ):
                continue
            out.append(e)
        return out

    def _with_optional_ocr(self, finder):
        def safe_filter(raw: list[Element] | None, *, force_ocr: bool = False) -> list[Element]:
            unfiltered = list(raw or [])
            if self.driver._detect_focus_hijack("youtube", unfiltered) or not unfiltered:
                self.driver.check_environment(unfiltered)
                if getattr(self.driver, "recovered_focus", False):
                    if force_ocr:
                        try:
                            recovered_raw = self.screen.elements(force_ocr=True)
                        except TypeError:
                            recovered_raw = self.screen.elements()
                    else:
                        recovered_raw = self.screen.elements()
                    unfiltered = list(recovered_raw or [])
            return filter_app_elements(unfiltered)

        try:
            return find_with_ocr_fallback(
                self.screen,
                finder,
                filter_fn=lambda raw: safe_filter(raw, force_ocr=False),
                ocr_filter_fn=lambda raw: safe_filter(raw, force_ocr=True),
            )
        except Exception as exc:  # noqa: BLE001 - OCR may be unavailable
            if _is_youtube_fatal_stop(exc):
                raise
            log.debug("youtube: OCR fallback unavailable (%s)", type(exc).__name__)
            elements = safe_filter(self.screen.elements(), force_ocr=False)
            return finder(elements), elements, False

    def _find_search_button_with_ocr(self) -> Element | None:
        _, height = self.screen.size()
        btn, _, _ = self._with_optional_ocr(
            lambda f_els: next((e for e in f_els if e.enabled and e.bounds[1] < height * 0.25 and e.says("Search")), None),
        )
        return btn

    def _run_search_query(self, query: str) -> list[Element]:
        if self.spec.seed_and_steer:
            allowed, why = reserve_live_search(
                self.phone, "youtube", query, ledger_path=self.driver.search_ledger_path, now=self.driver.wall_clock(),
            )
            if not allowed:
                log.info("youtube long search skipped by budget (%s)", why)
                return []
        res_els = self._submit_results_query(query, emit_step=True)
        if not res_els:
            return []
        width, height = self.screen.size()
        vchip = next((e for e in res_els if e.enabled and e.bounds[1] < height * 0.30 and e.says("Videos")), None)
        if vchip is not None and self.driver.safe_tap(vchip):
            self.driver.sleep(2.2)
            res_els = filter_app_elements(self.screen.elements())

        cards = self._video_cards(res_els, width, height)
        for _ in range(3):
            if cards:
                break
            if hasattr(self.screen, "swipe_curve"):
                plan = self.driver.human.curve_swipe(
                    (width * 0.5, height * 0.72),
                    (width * 0.5, height * 0.28),
                    width=width,
                    height=height,
                    duration_s=0.65,
                )
                self.screen.swipe_curve(plan)
            else:
                self.phone.swipe(int(width * 0.5), int(height * 0.72), int(width * 0.5), int(height * 0.28), 650)
            self.driver.sleep(2.2)
            cards = self._video_cards(filter_app_elements(self.screen.elements()), width, height)
        if not cards:
            self.driver.emit_search(query, ok=False)
            self.poster._back_to_feed()
            return []
        self.driver.emit_search(query, ok=True)
        return cards

    @staticmethod
    def _has_search_input(els: list[Element]) -> bool:
        """True when the search field is open. A new account's empty Home has a "Search YouTube" button in the middle of
        the page (2026-12-24); only the one in the top bar is the field."""
        return any(
            e.resource_id.endswith(":id/search_edit_text") or (e.says("Search YouTube") and e.bounds[1] < TOP_BAR_MAX_Y)
            for e in els
        )

    def _open_search_edit(self, *, allow_existing_query: bool = False) -> bool:
        _, height = self.screen.size()
        for attempt in range(3):
            raw = self.screen.elements()
            cur = filter_app_elements(raw)
            if self._has_search_input(cur):
                return True
            current_query = (
                next((e for e in cur if e.enabled and e.resource_id.endswith(":id/search_query")), None)
                if allow_existing_query
                else None
            )
            btn = (
                current_query
                or next((e for e in cur if e.enabled and e.bounds[1] < height * 0.25 and e.says("Search")), None)
                or self._find_search_button_with_ocr()
            )
            if btn is None:
                self.driver.check_environment(raw)
                if getattr(self.driver, "recovered_focus", False):
                    continue
                if attempt < 2:
                    home_tab = next(
                        (e for e in cur if e.enabled and e.bounds[1] > height * 0.85 and e.says("Home")),
                        None,
                    )
                    if home_tab is not None and self.driver.safe_tap(home_tab):
                        self.driver.pause(1.5)
                        continue
                    if hasattr(self.screen, "press_back"):
                        self.screen.press_back()
                        self.driver.pause(1.2)
                        self.driver.check_environment(self.screen.elements())
                        continue
                return False
            if not self.driver.safe_tap(btn):
                return False
            self.driver.pause(1.2)
            after = filter_app_elements(self.screen.elements())
            if current_query is not None:
                clear = next((e for e in after if e.enabled and e.resource_id.endswith(":id/search_clear")), None)
                if clear is not None and self.driver.safe_tap(clear):
                    self.driver.pause(0.4)
                    after = filter_app_elements(self.screen.elements())
            if self._has_search_input(after):
                return True
            still_chrome = any(
                e.resource_id.endswith(":id/youtube_logo") or e.says("Search")
                or (e.bounds[1] > height * 0.85 and e.says("Home"))
                for e in after
            )
            if not still_chrome:
                ocr_hit, _, _ = self._with_optional_ocr(lambda els: True if self._has_search_input(els) else None)
                if ocr_hit:
                    return True
        return False

    def _submit_results_query(self, query: str, *, emit_step: bool = False) -> list[Element]:
        current = filter_app_elements(self.screen.elements())
        _check_youtube_signin_block(current)
        if emit_step:
            self.driver.emit({"t": "step", "job": self.spec.job_id, "name": "search", "query": query})
        if not self._open_search_edit(allow_existing_query=not emit_step):
            if emit_step:
                self.driver.emit_search(query, ok=False)
            return []
        submitted_via_suggestion = False
        try:
            self.screen.type_text(query, index=0)
        except (TimeoutError, RuntimeError) as exc:
            if _is_youtube_fatal_stop(exc):
                raise
            # Self-heal ANR/IME timeout during typing: dismiss popups via elements(), tap exact recent suggestion if visible, else retry once.
            _, height = self.screen.size()
            want_q = " ".join(strip_bidi(query).casefold().split())
            cur_els = self._read_checked_elements()
            suggestion = next(
                (
                    e
                    for e in cur_els
                    if e.enabled
                    and e.resource_id.endswith(":id/text")
                    and height * 0.10 <= e.bounds[1] <= height * 0.85
                    and " ".join(strip_bidi(e.text or e.desc).casefold().split()) == want_q
                ),
                None,
            )
            if suggestion is not None and self.driver.safe_tap(self._clickable_enclosing(cur_els, suggestion)):
                submitted_via_suggestion = True
            elif self._open_search_edit(allow_existing_query=True):
                self.screen.type_text(query, index=0)
            else:
                raise
        if not submitted_via_suggestion:
            self.driver.pause(0.55)
            self.driver.submit_search()
        self.driver.pause(2.5)
        elements = self._search_results(query)
        if not elements and emit_step:
            self.driver.emit_search(query, ok=False)
            self._return_to_home()
        return elements

    def _litho_shorts_grid_tiles(
        self,
        elements: list[Element],
        width: int,
        height: int,
        *,
        expected_query: str,
    ) -> list[GridTile] | None:
        """Return verified 2x2 Litho Shorts tiles under `:id/results` after Type: Shorts filter."""
        want_q = " ".join(strip_bidi(expected_query).casefold().split())
        if not want_q:
            return None
        query_el = next((e for e in elements if e.resource_id.endswith(":id/search_query")), None)
        if query_el is None:
            return None
        actual_q = " ".join(strip_bidi(query_el.text or query_el.desc).casefold().split())
        if actual_q != want_q:
            return None
        if any(
            e.resource_id.endswith((":id/search_edit_text", ":id/filter_dialog_content"))
            for e in elements
        ):
            return None
        res_box = next((e for e in elements if e.resource_id.endswith(":id/results") and e.area > 0), None)
        if res_box is None:
            return None
        rx1, ry1, rx2, ry2 = res_box.bounds
        if (
            (rx2 - rx1) < width * 0.88
            or ry1 < height * 0.08
            or ry2 > height * 0.96
            or (ry2 - ry1) < height * 0.45
        ):
            return None

        def _overlaps(a: tuple[int, int, int, int], b: tuple[int, int, int, int], pad: int = 0) -> bool:
            return not (a[2] <= b[0] + pad or b[2] <= a[0] + pad or a[3] <= b[1] + pad or b[3] <= a[1] + pad)

        for e in elements:
            if not e.area:
                continue
            low = " ".join(strip_bidi(f"{e.text} {e.desc}").casefold().split())
            if not low:
                continue
            in_results = _overlaps(e.bounds, res_box.bounds)
            if in_results and (_LITHO_AD_RE.search(low) or low in _LITHO_OVERLAY_REJECT):
                return None
            if low in _LITHO_OVERLAY_REJECT and not (
                e.bounds[1] >= height * 0.85 or e.resource_id.endswith((":id/search_query", ":id/search_clear"))
            ):
                return None

        raw_tiles: list[Element] = []
        seen_bounds: set[tuple[int, int, int, int]] = set()
        for e in elements:
            if not e.enabled or e.text or e.desc or e.resource_id or not e.area:
                continue
            x1, y1, x2, y2 = e.bounds
            if not (rx1 - 2 <= x1 < x2 <= rx2 + 2 and ry1 - 2 <= y1 < y2 <= ry2 + 2):
                continue
            tw = x2 - x1
            th = y2 - y1
            if not (width * 0.40 <= tw <= width * 0.54 and height * 0.22 <= th <= height * 0.55 and th > tw * 1.15):
                continue
            in_left = x2 <= width * 0.52
            in_right = x1 >= width * 0.48
            if not (in_left or in_right):
                continue
            if e.bounds in seen_bounds:
                continue
            seen_bounds.add(e.bounds)
            raw_tiles.append(e)

        raw_tiles.sort(key=lambda e: (e.bounds[1], e.bounds[0]))
        if len(raw_tiles) < 2:
            return None
        for idx, tile in enumerate(raw_tiles):
            if any(_overlaps(tile.bounds, other.bounds, pad=4) for other in raw_tiles[idx + 1:]):
                return None

        # Reject any tile overlapped by a clickable/labeled/forbidden overlay control.
        safe_tiles: list[Element] = []
        for tile in raw_tiles:
            tainted = False
            for other in elements:
                if other is tile or other.bounds == tile.bounds or not other.area:
                    continue
                if other.bounds[0] <= rx1 and other.bounds[2] >= rx2 and (other.bounds[3] - other.bounds[1]) >= (tile.bounds[3] - tile.bounds[1]):
                    continue  # Enclosing row/results container
                if _overlaps(tile.bounds, other.bounds, pad=4):
                    if not is_safe_warmup_target(other) or other.clickable or other.text or other.desc:
                        tainted = True
                        break
            if not tainted:
                safe_tiles.append(tile)
        if len(safe_tiles) < 2:
            return None

        # Optional OCR enrichment/safety check from actual screen when supported.
        ocr_labels: list[Element] = []
        try:
            ocr_raw = filter_app_elements(self.screen.elements(force_ocr=True))
            existing_sigs = {(e.bounds, e.text, e.desc) for e in elements}
            ocr_labels = [
                e for e in ocr_raw
                if (e.text or e.desc) and (e.bounds, e.text, e.desc) not in existing_sigs
            ]
        except Exception as exc:  # noqa: BLE001 - OCR may be unavailable
            if _is_youtube_fatal_stop(exc):
                raise
            ocr_labels = []

        for e in ocr_labels:
            low = " ".join(strip_bidi(f"{e.text} {e.desc}").casefold().split())
            if low in {"open with", "google play store", "palm store", "sign in", "apply", "search filters"}:
                return None

        cards: list[GridTile] = []
        for tile in safe_tiles:
            tile_texts: list[str] = []
            tainted = False
            for o in ocr_labels:
                cx, cy = o.center
                if tile.bounds[0] <= cx <= tile.bounds[2] and tile.bounds[1] <= cy <= tile.bounds[3]:
                    raw_txt = strip_bidi(o.text or o.desc).strip()
                    low = " ".join(raw_txt.casefold().split())
                    if not low:
                        continue
                    if _LITHO_AD_RE.search(low) or low in _LITHO_OVERLAY_REJECT:
                        tainted = True
                        break
                    tile_texts.append(raw_txt)
            if tainted:
                continue
            label = " ".join(" ".join(tile_texts).casefold().split())
            cards.append(GridTile(tile, label))

        has_left = any(c.element.center[0] < width * 0.5 for c in cards)
        has_right = any(c.element.center[0] >= width * 0.5 for c in cards)
        if len(cards) < 2 or not (has_left and has_right):
            return None
        return cards

    def _uses_guarded_screen(self) -> bool:
        mod = sys.modules.get("robotapp.warmup.nichebench")
        guarded_cls = getattr(mod, "GuardedScreen", None) if mod is not None else None
        if guarded_cls is not None and isinstance(self.screen, guarded_cls):
            return True
        return any(
            cls.__name__ == "GuardedScreen" and cls.__module__ == "robotapp.warmup.nichebench"
            for cls in type(self.screen).__mro__
        )

    def _recover_blank_shorts_grid_and_watch(
        self,
        query: str,
        *,
        deadline: datetime | None = None,
        seed_deadline_t: float | None = None,
        verified_state: Nsf2VerifiedLoopState | None = None,
        seen_clips: set[str] | None = None,
        emit_search_ok: bool = True,
    ) -> bool:
        """Recover from a verified blank Litho Shorts grid without tapping blank tiles or spending a second search."""
        from .youtube_route import is_blank_litho_shorts_grid, recover_from_blank_shorts_grid

        width, height = self.screen.size()
        cur = self._read_checked_elements()
        if not is_blank_litho_shorts_grid(cur, (width, height), expected_query=query):
            return False

        res = recover_from_blank_shorts_grid(
            self,
            expected_query=query,
            verify_player=True,
            allow_channel_refilter=True,
        )
        if not res.ok or not res.player_verified or not res.verified_handle:
            return False

        handle = res.verified_handle
        allowlist = platform_seed_allowlist(self.driver.brand_ref(), "youtube")
        title = str(allowlist.get(handle, {}).get("verified_title") or "")
        profile_event: dict[str, Any] = {
            "t": "seed_profile",
            "app": "youtube",
            "expected": handle,
            "actual": handle,
            "ok": True,
            "wrong_profile": False,
        }
        if title:
            profile_event["display_name"] = title
        self.driver.emit(profile_event)
        long_session = self._is_nsf2_long_session()
        eff_seed_deadline = (
            seed_deadline_t
            if seed_deadline_t is not None
            else (self._nsf2_seed_deadline(self.driver.clock()) if long_session else self.driver.clock() + MAX_YT_SEED_PHASE_S)
        )
        total_watch_s = float(self.spec.targets.get("watch_time_s") or 0)
        limits = [limit for limit in (deadline, self.spec.must_finish_by) if limit is not None]
        finish_by = min(limits) if limits else None

        def watch_left() -> float:
            if long_session:
                left = self._seed_watch_left(eff_seed_deadline)
            else:
                left = max(0.0, total_watch_s - self.driver.watch_s)
            if finish_by is not None:
                left = min(left, (finish_by - self.driver.wall_clock()).total_seconds())
            return max(0.0, left)

        target_count = 1 if self.spec.test_mode else _NSF2_LONG_SESSION_TARGET_SHORTS
        if verified_state is None and long_session:
            verified_state = Nsf2VerifiedLoopState(self.driver, target=target_count)
        if seen_clips is None:
            seen_clips = set()

        drift = SearchStreamDrift(
            window_size=_NSF2_LONG_SESSION_DRIFT_WINDOW,
            off_threshold=_NSF2_LONG_SESSION_DRIFT_OFF,
        )
        watched = 0
        search_credited = not emit_search_ok
        consec_non_creator = 0
        budget_exhausted = False
        max_chain = max(25, verified_state.max_raw_attempts + 6) if verified_state is not None else 80

        max_non_niche_skips = 6
        non_niche_skips = 0
        consec_ads = 0
        for _ in range(max_chain):
            if (verified_state is not None and verified_state.exhausted()) or watch_left() < 1.5:
                break
            cur = self._wait_shorts_ready(self._read_checked_elements())
            cur, is_ad_frame = self._resolve_shorts_frame(cur)
            if cur is None:
                if is_ad_frame and consec_ads < 3 and watch_left() >= 1.5:
                    consec_ads += 1
                    self.driver.swipe_next_feed_item()
                    continue
                break
            consec_ads = 0
            creator, caption = self._extract_shorts_meta_with_ocr(cur)
            combined = f"{creator} {caption}".strip()
            sig = extract_niche_signals(
                "youtube",
                cur,
                creator=creator,
                caption=caption,
                screen_size=self.screen.size(),
            )
            niche_text = sig.text or combined
            creator_ref = creator or sig.primary_handle
            is_ad = bool(_LITHO_AD_RE.search(combined))
            is_creator = bool(creator) and self._matches_seed_creator(handle, title, creator, cur)
            kind = "off" if is_ad else self.driver.clip_kind(niche_text, creator=creator_ref)
            if (
                long_session
                and creator and caption
                and not creators.is_niche(niche_text, self.driver.brand_ref(), creator_handle=creator_ref)
            ):
                non_niche_skips += 1
                if non_niche_skips >= max_non_niche_skips:
                    return False
                if watch_left() < 1.5:
                    break
                self.driver.swipe_next_feed_item()
                continue
            if is_ad and is_creator:
                if consec_ads < 4 and watch_left() >= 1.5:
                    consec_ads += 1
                    self.driver.swipe_next_feed_item()
                    continue
                break
            if is_ad or not is_creator or not caption or kind != "niche":
                drift.record("off")
                consec_non_creator += 1
                if drift.should_leave() or consec_non_creator >= 2:
                    self.driver.emit({
                        "t": "seed_drift",
                        "app": "youtube",
                        "handle": handle,
                        "actual_creator": creator,
                        "kind": kind,
                        "off_in_window": drift.off_in_window,
                    })
                    break
                if watch_left() < 1.5:
                    break
                self.driver.swipe_next_feed_item()
                continue

            clip_id = stable_target_id("youtube", creator, caption)
            if not clip_id or clip_id in seen_clips:
                break

            min_s = 1.0 if self.spec.test_mode else 3.0
            avail = watch_left()
            if avail < min_s:
                budget_exhausted = True
                break
            full = False
            try:
                spent, full = self.driver.watch_niche_item(
                    cur, limit_s=avail, min_watch_s=min_s, keep_open=True,
                )
                item = self.driver.item
                if spent > 0:
                    self.driver.videos_seen += 1
                if full and item is not None:
                    seen_clips.add(clip_id)
                    watched += 1
                    drift.record("niche")
                    consec_non_creator = 0
                    non_niche_skips = 0
                    self.driver.observe_niche_clip(
                        creator=creator_ref,
                        caption=caption,
                        niche_text=niche_text,
                        clip_id=clip_id,
                    )
                    if not search_credited:
                        self.driver.emit_search(query, ok=True)
                        search_credited = True
                    self.driver.emit({
                        "t": "seed_watch",
                        "app": "youtube",
                        "handle": handle,
                        "kind": "short",
                        "full_watch": True,
                        "length_source": item["len_src"],
                        "est_len_s": item["est_len_s"],
                        "watch_s": round(spent, 2),
                    })
                    if (not self._is_nsf2_long_session()) or bool(getattr(self.driver, "allow_writes", False)):
                        from .niche_writes import maybe_follow_inline_niche_creator, maybe_like_current_niche_item

                        write_author = creator_ref or handle
                        maybe_like_current_niche_item(
                            self, cur, target_id=clip_id, author_handle=write_author, caption=caption,
                        )
                        maybe_follow_inline_niche_creator(
                            self, cur, author_handle=write_author,
                        )
            finally:
                self.driver.end_item()
            if full and verified_state is not None:
                verified_state.record_full_watch()
            if (verified_state is not None and verified_state.exhausted()) or watch_left() < 1.5:
                break
            self.driver.swipe_next_feed_item()

        if (
            res.route_kind == "channel_shorts_tab"
            and not budget_exhausted
            and verified_state is not None
            and not verified_state.exhausted()
            and watch_left() >= 1.5
        ):
            self._back_to_channel(handle)
            extra = self._watch_seed_channel_long_session(
                handle,
                title,
                eff_seed_deadline,
                verified_state=verified_state,
                seen_clips=seen_clips,
            )
            if extra > 0:
                watched += extra
                if not search_credited:
                    self.driver.emit_search(query, ok=True)
                    search_credited = True

        if watched > 0:
            self._seeded = True
            self._seed_attempted.add(handle)
            if handle not in self._seeded_handles:
                self._seeded_handles.append(handle)
            return True
        return False

    def _run_search_stream(self, *, deadline: datetime | None = None) -> bool:
        from .youtube_route import is_blank_litho_shorts_grid

        width, height = self.screen.size()
        applied_shorts_query = {"q": ""}
        require_guarded_recovery = self._uses_guarded_screen() or self._is_nsf2_long_session()

        def read_tiles(elements: list[Element]) -> list[GridTile] | None:
            if not any(e.resource_id.endswith(":id/search_query") for e in elements):
                return None
            cards = video_grid(elements, (width, height), "Shorts", explicit=lambda e: (
                e.resource_id.endswith((":id/reel_item", ":id/reel_item_container"))
                or (e.desc or e.text).casefold().rstrip().endswith((" - shorts", ", shorts"))
            ))
            if cards:
                return cards
            if applied_shorts_query["q"]:
                if require_guarded_recovery and is_blank_litho_shorts_grid(
                    elements, (width, height), expected_query=applied_shorts_query["q"],
                ):
                    return None
                litho = self._litho_shorts_grid_tiles(
                    elements, width, height, expected_query=applied_shorts_query["q"],
                )
                if litho:
                    return litho
            return cards

        def open_grid(query: str) -> bool:
            applied_shorts_query["q"] = ""
            if self._is_nsf2_long_session():
                self._nsf2_search_used = True
            results = self._submit_results_query(query)
            dl_mono = (
                self.driver.clock() + max(0.0, (deadline - self.driver.wall_clock()).total_seconds())
                if deadline is not None
                else None
            )
            ok = bool(results) and self._call_open_channel_filter(results, height, label="Shorts", deadline=dl_mono)
            if ok:
                applied_shorts_query["q"] = query
            return ok

        def verify_item(elements: list[Element], creator: str, _caption: str, tile: GridTile) -> bool:
            if self._ensure_shorts_playing(elements) is None:
                return False
            if not tile.element.clickable:
                return bool(creator.strip())
            return True

        return run_search_stream(
            self.driver, open_grid=open_grid, read_tiles=read_tiles, metadata=self._extract_shorts_meta_with_ocr,
            like_button=self._find_video_like,
            fallback=lambda query: self._recover_blank_shorts_grid_and_watch(query, deadline=deadline),
            deadline=deadline, verify_item=verify_item,
        )

    def _search_and_watch_long(self, phase_target_s: float, *, query_override: str | None = None) -> None:
        if query_override is not None:
            candidates = [query_override]
        else:
            candidates = self.driver.planned_queries(limit=2)
            if not candidates:
                anchor = (self.spec.anchor_query or "").strip()
                candidates = [anchor] if anchor else []
        try:
            cards: list[Element] = []
            used_query = ""
            for q in candidates:
                if self.spec.seed_and_steer:
                    allowed, why = live_search_allowed(
                        self.phone, "youtube", ledger_path=self.driver.search_ledger_path, now=self.driver.wall_clock(),
                    )
                    if not allowed:
                        log.info("youtube long search deferred by budget (%s)", why)
                        break
                if not self.driver.take_niche_search():
                    break
                self.driver.search_plan.note_query_started(q)
                cards = self._run_search_query(q)
                if cards:
                    used_query = q
                    break
            if not cards:
                return

            width, height = self.screen.size()
            self.driver.report_screen_discoveries(filter_app_elements(self.screen.elements()), current_query=used_query)
            if getattr(self.driver, "watch_variety_deep_scroll", True):
                deep_swipes = plan_deep_scrolls(self.driver.variety_rng, test_mode=self.spec.test_mode, min_swipes=1, max_swipes=3)
                if deep_swipes:
                    scroll_surface_deeper(self.driver, self.screen, swipes=deep_swipes, pause_s=1.2)
                    deeper_els = self._read_checked_elements()
                    deeper_cards = self._video_cards(deeper_els, width, height)
                    if deeper_cards:
                        cards = deeper_cards

            diverse_cards = select_diverse_candidates(
                cards,
                watched_memory=self.driver.watched_memory,
                brand=self.driver.watched_brand_key(),
                platform="youtube",
                label_fn=lambda c: f"{c.text} {c.desc}".strip(),
                rng=self.driver.variety_rng,
                now=self.driver.wall_clock(),
                test_mode=self.spec.test_mode,
            )
            for _ in range(2):
                if diverse_cards or self.driver.watch_s >= phase_target_s:
                    break
                scroll_surface_deeper(self.driver, self.screen, swipes=1, pause_s=1.2)
                more_els = self._read_checked_elements()
                more = self._video_cards(more_els, width, height)
                diverse_cards = select_diverse_candidates(
                    more,
                    watched_memory=self.driver.watched_memory,
                    brand=self.driver.watched_brand_key(),
                    platform="youtube",
                    label_fn=lambda c: f"{c.text} {c.desc}".strip(),
                    rng=self.driver.variety_rng,
                    now=self.driver.wall_clock(),
                    test_mode=self.spec.test_mode,
                )
            if not diverse_cards:
                self.poster._back_to_feed()
                return

            total_watch_s = float(self.spec.targets.get("watch_time_s") or 0)
            max_videos = 1 if self.spec.test_mode else 4
            for card in diverse_cards[:max_videos]:
                if self.driver.watch_s >= phase_target_s:
                    break
                card_label = f"{card.text} {card.desc}".strip()
                parsed_dur = parse_duration_s(card_label)
                if not self.driver.safe_tap(card):
                    continue
                self.driver.sleep(2.5)
                self._skip_preroll_if_present()
                # S2 (2026-12-13): open a long-form clip so the write gate knows its length (rules.py).
                self.driver.begin_item("niche", est_len_s=parsed_dur, len_src="ui" if parsed_dur else "", long_form=True)

                want_s = plan_long_watch_s(self.driver.rng, parsed_dur, test_mode=self.spec.test_mode)
                want_s = min(want_s, max(6.0, phase_target_s - self.driver.watch_s))
                half = want_s / 2.0
                self.driver.watch_slice_loop(half)
                # Gentle mid-watch scroll on description/comments below player
                if not self.spec.test_mode and hasattr(self.screen, "swipe_curve"):
                    height = self.screen.size()[1]
                    plan = self.driver.human.curve_swipe(
                        (width * 0.5, height * 0.72),
                        (width * 0.5, height * 0.52),
                        width=width,
                        height=height,
                        duration_s=0.3,
                    )
                    self.screen.swipe_curve(plan)
                self.driver.watch_slice_loop(max(0.0, want_s - half))
                self.driver.videos_seen += 1

                watch_els = self._read_checked_elements()
                title, creator = self._extract_watch_meta(watch_els)
                title, creator = clean_youtube_watch_meta(title, creator, card_label)
                self.driver.record_watched_video(creator=creator, title=title, card_label=card_label)
                if not self.driver.is_own_handle(creator):
                    combined = f"{title} {creator}".strip()
                    sig = extract_niche_signals(
                        "youtube",
                        watch_els,
                        creator=creator,
                        caption=title,
                        screen_size=self.screen.size(),
                    )
                    niche_text = sig.text or combined
                    creator_ref = creator or sig.primary_handle
                    if not self.driver.is_own_handle(creator_ref):
                        is_matched = self.driver.is_niche_text(niche_text, creator=creator_ref)
                        if is_matched:
                            self.driver.report_niche_video_discoveries(
                                creator=creator_ref,
                                title_or_caption=title,
                                search_topic=sig.search_topic,
                            )
                        if (is_matched or not self.spec.niche_keywords) and (
                            self.driver.watch_s >= self.spec.engage_after_s
                        ):
                            tid = stable_target_id("youtube", creator, title)
                            if tid:
                                self.driver.observe_niche_clip(
                                    creator=creator_ref,
                                    caption=title,
                                    niche_text=niche_text,
                                    clip_id=tid,
                                )
                                est_left = max(1.0, (total_watch_s - self.driver.watch_s) / AVG_FEED_ITEM_S) if total_watch_s > self.driver.watch_s else 2.0
                                self._maybe_engage_watch(watch_els, tid, creator, title, est_left=est_left)
                self.poster._back_to_feed()
        finally:
            self.driver.search_plan.clear_active_query()

    def _close_miniplayer(self, els: list[Element]) -> bool:
        """Close a floating minimized YouTube player if it covers channel content."""
        close_btn = next(
            (
                e for e in els
                if e.enabled
                and e.clickable
                and (
                    e.resource_id.endswith(":id/modern_miniplayer_close")
                    or e.says("Close minimized player")
                )
            ),
            None,
        )
        if close_btn is not None and self.driver.safe_tap(close_btn):
            self.driver.sleep(0.8)
            return True
        return False

    def _back_to_channel(self, expected_handle: str) -> None:
        _, height = self.screen.size()
        for attempt in range(4):
            raw = self.screen.elements()
            self.driver.check_environment(raw)
            if getattr(self.driver, "recovered_focus", False):
                raw = self.screen.elements()
            els = filter_app_elements(raw)
            has_channel_tabs = any(
                height * 0.08 <= e.bounds[1] <= height * 0.72 and (e.says("Videos") or e.says("Shorts"))
                for e in els
            )
            has_miniplayer = any(
                e.resource_id.endswith((":id/floaty_bar_controls_view", ":id/modern_miniplayer_close"))
                or e.says("Minimized player")
                for e in els
            )
            if has_channel_tabs and has_miniplayer:
                self._close_miniplayer(els)
                return
            if not self._seed_playing(els, shorts=True) and not self._seed_playing(els, shorts=False):
                if has_channel_tabs or (
                    expected_handle and any(handles_equal(strip_bidi(e.text or e.desc), expected_handle) for e in els)
                ):
                    return
            if attempt < 3:
                self.screen.press_back()
                self.driver.sleep(1.0)

    def _return_to_home(self) -> None:
        _, height = self.screen.size()
        for _ in range(6):
            els = filter_app_elements(self.screen.elements())
            home = next((e for e in els if e.enabled and e.bounds[1] > height * 0.85 and e.says("Home")), None)
            if home is not None:
                if not home.selected and self.driver.safe_tap(home):
                    self.driver.sleep(1.0)
                return
            self.screen.press_back()
            self.driver.sleep(1.0)
        self.poster._back_to_feed()

    def _is_nsf2_long_session(self) -> bool:
        return getattr(self.driver, "nsf2_long_session", False) is True

    def _nsf2_seed_deadline(self, start: float) -> float:
        total_watch_s = float(self.spec.targets.get("watch_time_s") or 0)
        max_phase_s = max(MAX_YT_SEED_PHASE_S, min(_NSF2_LONG_SESSION_MAX_PHASE_S, total_watch_s * 0.85 + 180.0))
        deadline = start + max_phase_s
        if self.spec.must_finish_by is not None:
            wall_left = (self.spec.must_finish_by - self.driver.wall_clock()).total_seconds()
            if wall_left <= 0:
                return start
            tail_s = min(15.0, max(5.0, wall_left * 0.04)) if wall_left > 30.0 else min(8.0, wall_left * 0.15)
            deadline = min(deadline, start + max(0.0, wall_left - tail_s))
        return deadline

    def _seed_watch_left(self, deadline: float) -> float:
        total_watch_s = float(self.spec.targets.get("watch_time_s") or 0)
        if self._is_nsf2_long_session():
            feed_reserve_s = min(90.0, max(25.0, total_watch_s * 0.12)) if total_watch_s > 60.0 else 0.0
            target_seed_s = max(0.0, total_watch_s - feed_reserve_s)
            watched_s = self.driver.watch_stats()["niche_watch_s"]
            remaining = max(0.0, min(_NSF2_LONG_SESSION_MAX_PHASE_S, target_seed_s - watched_s))
            left = min(remaining, deadline - self.driver.clock())
            if self.spec.must_finish_by is not None:
                wall_left = (self.spec.must_finish_by - self.driver.wall_clock()).total_seconds()
                tail_s = min(15.0, max(5.0, wall_left * 0.04)) if wall_left > 30.0 else min(8.0, wall_left * 0.15)
                left = min(left, wall_left - tail_s)
            return max(0.0, left)
        remaining = seed_watch_budget_s(
            total_watch_s,
            watched_s=self.driver.watch_stats()["niche_watch_s"],
            target_niche_share=0.85,
            max_phase_s=MAX_YT_SEED_PHASE_S,
        )
        left = min(remaining, deadline - self.driver.clock())
        if self.spec.must_finish_by is not None:
            wall_left = (self.spec.must_finish_by - self.driver.wall_clock()).total_seconds() - 55.0
            left = min(left, wall_left)
        return max(0.0, left)

    def _own_handles(self) -> set[str]:
        return self.spec.own_handles | {self.spec.account_handle, self.driver.handle or ""}

    def _seed_history_path(self) -> Path | None:
        ledger = self.driver.search_ledger_path
        return Path(ledger).with_name("recent_seeds.json") if ledger is not None else None

    def _uses_seed_history(self) -> bool:
        return self.driver.search_ledger_path is not None or getattr(self.phone, "serial", "") != "fake:5555"

    def _run_seed_phase(self) -> bool:
        long_session = self._is_nsf2_long_session()
        if long_session:
            target_total = 1 if self.spec.test_mode else _NSF2_LONG_SESSION_TARGET_SHORTS
            prior_verified = nsf2_verified_watch_count(self.driver)
            if prior_verified is not None and prior_verified >= target_total:
                self._seeded = True
                self.driver.emit({
                    "t": "seed_phase_done", "app": "youtube", "ok": True,
                    "seeded_handles": [], "seed_phase_s": 0.0,
                })
                return True
        if long_session and self._nsf2_search_used:
            return False
        start = self.driver.clock()
        deadline = self._nsf2_seed_deadline(start) if long_session else start + MAX_YT_SEED_PHASE_S
        if not self._seed_watch_left(deadline) or not self.driver.niche_search_left():
            return False
        allowed, why = live_search_allowed(
            self.phone, "youtube", ledger_path=self.driver.search_ledger_path, now=self.driver.wall_clock(),
        )
        if not allowed:
            log.info("youtube seed phase deferred by budget (%s)", why)
            return False
        recent = None
        if self._uses_seed_history():
            try:
                recent = recent_seeded_handles("youtube", ledger_path=self._seed_history_path())
            except OSError:
                log.warning("Could not read the YouTube seed history")
        excluded = self._seed_attempted | {norm_handle_strict(handle) for handle in self._own_handles()}
        targets = pick_seed_targets(self.driver.brand_ref(), "youtube", used_handles=excluded, recent_handles=recent)
        targets = self.driver.search_plan.rank_seed_targets(targets)
        if getattr(self.phone, "serial", "") == "fake:5555" and self._seed_attempted:
            fixture_handles = getattr(self.screen, "expected_seed_handles", ())
            if fixture_handles:
                targets = [t for t in targets if any(verify_allowlisted_handle(h, t) for h in fixture_handles)]
        seen = len(self._seeded_handles)
        if targets and self.driver.take_niche_search():
            target = targets[0]
            try:
                self._seed_channel(target, seed_deadline_t=deadline)
            finally:
                self._seed_attempted.add(norm_handle_strict(target.handle))
        seeded = self._seeded_handles[seen:]
        self._seeded |= bool(seeded)
        self.driver.emit({
            "t": "seed_phase_done", "app": "youtube", "ok": bool(seeded),
            "seeded_handles": seeded, "seed_phase_s": round(self.driver.clock() - start, 2),
        })
        return bool(seeded)

    def _seed_channel(self, target: SeedTarget, *, seed_deadline_t: float) -> bool:
        long_session = self._is_nsf2_long_session()
        if long_session and self._nsf2_search_used:
            return False
        allowed, why = reserve_live_search(
            self.phone, "youtube", target.query, ledger_path=self.driver.search_ledger_path, now=self.driver.wall_clock(),
        )
        if not allowed:
            log.info("youtube seed search skipped by budget (%s)", why)
            self.driver.release_niche_search()
            return False
        if long_session:
            self._nsf2_search_used = True

        self.driver.emit({"t": "step", "job": self.spec.job_id, "name": "search", "query": target.query})
        _check_youtube_signin_block(self.screen.elements())
        if not self._open_search_edit(allow_existing_query=False):
            self._emit_seed_search_attempt(target.handle)
            self.driver.emit_search(target.query, ok=False)
            return False
        self.screen.type_text(target.query, index=0)
        self.driver.pause(0.55)
        self.driver.submit_search()
        self.driver.pause(2.5)

        results = self._search_results(target.query)
        if not results:
            self._emit_seed_search_attempt(target.handle)
            self.driver.emit_search(target.query, ok=False)
            self._return_to_home()
            return False

        allowlist = platform_seed_allowlist(self.driver.brand_ref(), "youtube")
        identities = {
            norm_handle_strict(handle): target.title_for(handle) or allowlist.get(norm_handle_strict(handle), {}).get("verified_title", "")
            for handle in (*target.all_handles(), *allowlist)
            if handle and not is_own_account(handle, self._own_handles())
            and norm_handle_strict(handle) not in self._seed_attempted
        }
        width, height = self.screen.size()
        # All results can have a real channel link nested inside a video result,
        # or already display a featured channel card with Subscribe + View Channel.
        direct = self._channel_result_matches(results, identities, direct_only=True)
        # The search for a channel name shows its featured card. Look for its View Channel button also when a
        # video below has a channel link (2026-12-27: OverSimplified was on screen, but the filter menu was opened).
        view_channel_hits = self._featured_channel_matches(results, identities)
        expanding_sponsored_tops = [
            e.bounds[1]
            for e in results
            if e.area
            and e.bounds[1] >= height * 0.10
            and e.bounds[3] > height * 0.60
            and any(strip_bidi(v).casefold().startswith("sponsored") for v in (e.text, e.desc) if v)
        ]
        unblocked_view_channel = [
            (h, el)
            for h, el in view_channel_hits
            if el.says("View Channel")
            and (
                el.center[1] < height * 0.60
                or not any(s_top < el.center[1] for s_top in expanding_sponsored_tops)
            )
        ]
        filtered = bool(unblocked_view_channel)
        filter_applied = False
        has_chip_bar = any(e.says("filters") or e.resource_id.endswith(":id/chip_bar_container") for e in results)
        if not filtered and (not direct or not has_chip_bar) and self._seed_watch_left(seed_deadline_t):
            filter_applied = self._call_open_channel_filter(results, height, deadline=seed_deadline_t)
            filtered = filter_applied
        long_target = 1 if self.spec.test_mode else _NSF2_LONG_SESSION_TARGET_SHORTS
        verified_state = Nsf2VerifiedLoopState(self.driver, target=long_target) if long_session else None
        seen_clips: set[str] = set()
        attempted_profile = False
        verified_result = False
        seeded = False
        seeded_count = 0
        attempts = 0
        max_seeded = 4 if long_session else 2
        max_attempts = 6 if long_session else 4
        retried_filter = False
        scroll_retries = 0
        while seeded_count < max_seeded and attempts < max_attempts:
            if verified_state is not None and verified_state.exhausted():
                break
            attempts += 1
            if not self._seed_watch_left(seed_deadline_t):
                break
            if attempts > 1 and not filter_applied and not retried_filter:
                current = filter_app_elements(self.screen.elements())
                if not self._channel_result_matches(current, identities, direct_only=True):
                    retried_filter = True
                    filter_applied = self._call_open_channel_filter(current, height, deadline=seed_deadline_t)
                    if filter_applied:
                        filtered = True
            matches = self._find_channel_results(identities, filtered, seed_deadline_t)
            if not matches:
                if not filter_applied and not retried_filter and self._seed_watch_left(seed_deadline_t):
                    current = filter_app_elements(self.screen.elements())
                    if self._is_seed_search_results(current, target.query, height):
                        retried_filter = True
                        filter_applied = self._call_open_channel_filter(current, height, deadline=seed_deadline_t)
                        if filter_applied:
                            filtered = True
                            continue
                if seeded_count == 0 and self._recover_blank_shorts_grid_and_watch(
                    target.query,
                    seed_deadline_t=seed_deadline_t,
                    verified_state=verified_state,
                    seen_clips=seen_clips,
                    emit_search_ok=not verified_result,
                ):
                    seeded = True
                    verified_result = True
                    seeded_count += 1
                break
            handle, candidate = matches[0]
            # Each channel has its own expected identity, even when both share one query.
            self._emit_seed_search_attempt(handle)
            attempted_profile = True
            if not self.driver.safe_tap(candidate):
                break
            self.driver.sleep(2.2)
            page = filter_app_elements(self.screen.elements())
            if any(
                e.says(label)
                for e in page
                for label in ("Open with", "Palm Store", "Google Play Store", "Just once", "Always")
            ):
                self.screen.press_back()
                self.driver.sleep(1.2)
                current = filter_app_elements(self.screen.elements())
                if (
                    seeded_count == 0 and self._seed_watch_left(seed_deadline_t) and hasattr(self.screen, "swipe_curve")
                    and self._is_seed_search_results(current, target.query, height)
                ):
                    self._scroll_channel_results(width, height)
                    continue
                break
            if self._is_seed_search_results(page, target.query, height):
                retry_hits = self._channel_result_matches(page, {handle: identities[handle]}, filtered=filtered)
                if retry_hits and self.driver.safe_tap(retry_hits[0][1]):
                    self.driver.sleep(2.2)
                    page = filter_app_elements(self.screen.elements())
                if self._is_seed_search_results(page, target.query, height):
                    if not filter_applied and not retried_filter and self._seed_watch_left(seed_deadline_t):
                        retried_filter = True
                        filter_applied = self._call_open_channel_filter(page, height, deadline=seed_deadline_t)
                        if filter_applied:
                            filtered = True
                            continue
                    if scroll_retries < 1 and hasattr(self.screen, "swipe_curve") and self._seed_watch_left(seed_deadline_t):
                        scroll_retries += 1
                        self._scroll_channel_results(width, height)
                        continue
                    break
            if self._is_server_error_screen(page):
                log.warning("youtube seed: server error opening channel candidate; backing out")
                break
            actual = self._verify_seed_channel(handle, identities[handle])
            allowlisted_exact = actual == handle and (
                not long_session or any(handles_equal(handle, allowed_h) for allowed_h in allowlist)
            )
            profile_event = {
                "t": "seed_profile", "app": "youtube", "expected": handle, "actual": actual or "",
                "ok": allowlisted_exact, "wrong_profile": not allowlisted_exact,
            }
            if identities[handle]:
                profile_event["display_name"] = identities[handle]
            self.driver.emit(profile_event)
            if not allowlisted_exact:
                log.warning("youtube seed: wrong channel %r (expected %r); backing out", actual, handle)
                break
            ch_pc = (
                self.driver.search_plan.plan_creator_for(handle)
                or self.driver.search_plan.plan_creator_for(target.query)
            )
            if ch_pc is not None and ch_pc.id:
                self.driver.search_plan.set_active_source(ch_pc.id, text=ch_pc.text, kind="creator")
            else:
                self.driver.search_plan.clear_active_query()
            if not verified_result:
                self.driver.emit_search(
                    target.query,
                    ok=True,
                    kind="creator",
                    preserve_active_source=True,
                )
                verified_result = True
            # Leave room for a second creator when one is visible in the same results.
            channel_deadline = seed_deadline_t
            if not long_session and seeded_count == 0 and len(matches) > 1:
                channel_deadline = min(seed_deadline_t, self.driver.clock() + self._seed_watch_left(seed_deadline_t) * 0.56)
            watched = self._watch_seed_channel(
                handle,
                identities[handle],
                channel_deadline,
                max_long=0 if long_session else (1 if channel_deadline < seed_deadline_t else 2),
                verified_state=verified_state,
                seen_clips=seen_clips,
            )
            if watched:
                seeded = True
                seeded_count += 1
                self._seed_attempted.add(handle)
                self._seeded_handles.append(handle)
                self.driver.search_plan.mark_creator_used(handle, ok=True)
                if self._uses_seed_history():
                    try:
                        record_seeded_handle("youtube", handle, ledger_path=self._seed_history_path())
                    except OSError:
                        log.warning("Could not save the YouTube seed history")
            del identities[handle]
            if (
                (verified_state is not None and verified_state.exhausted())
                or seeded_count >= max_seeded
                or (not long_session and watched < 2)
                or (not long_session and self._seed_watch_left(seed_deadline_t) < 60.0)
                or not self._seed_watch_left(seed_deadline_t)
            ):
                break
            if not self._back_to_search(target.query):
                break
        if not attempted_profile:
            self._emit_seed_search_attempt(target.handle)
        if not verified_result:
            self.driver.emit_search(target.query, ok=False, kind="creator")
        self.driver.search_plan.clear_active_query()
        self._return_to_home()
        return seeded

    def _emit_seed_search_attempt(self, handle: str) -> None:
        self.driver.emit({"t": "seed_search_attempt", "app": "youtube", "expected": handle})

    @staticmethod
    def _is_seed_search_results(els: list[Element], query: str, height: int) -> bool:
        return any(e.resource_id.endswith(":id/search_query") for e in els) or (
            any(e.says(query) and e.bounds[1] < height * 0.12 for e in els)
            and any(e.says("filters") or e.resource_id.endswith(":id/chip_bar_container") for e in els)
        )

    def _back_to_search(self, query: str) -> bool:
        _, height = self.screen.size()
        for _ in range(5):
            els = filter_app_elements(self.screen.elements())
            if self._is_seed_search_results(els, query, height):
                return True
            if not any(e.says("Navigate up") or e.says("Back") for e in els) and any(
                e.says("Home") and e.bounds[1] > height * 0.85 for e in els
            ):
                break
            self.screen.press_back()
            self.driver.sleep(1.0)
        return False

    def _featured_channel_matches(self, els: list[Element], identities: dict[str, str]) -> list[tuple[str, Element]]:
        """The View Channel button of each wanted channel's featured card.

        Litho can expose the title only on the Subscribe button, so use the View Channel button of the same row.
        """
        height = self.screen.size()[1]
        sponsored = [
            el.bounds for el in els if el.area
            and any(label.startswith("sponsored") or label == "install"
                    for label in (strip_bidi(value).casefold() for value in (el.text, el.desc) if value))
        ]

        def is_ad(el: Element) -> bool:
            x, y = el.center
            return any(x1 <= x <= x2 and y1 <= y <= y2 for x1, y1, x2, y2 in sponsored)

        matches: list[tuple[str, Element]] = []
        for el in els:
            label = strip_bidi(el.desc or el.text).casefold()
            if not label.startswith("subscribe to ") or not el.enabled or is_ad(el):
                continue
            title_label = label.removeprefix("subscribe to ").rstrip(".")
            view = next((e for e in els if e.enabled and e.clickable and e.says("View Channel")
                         and height * 0.15 <= e.center[1] <= height * 0.85
                         and abs(e.center[1] - el.center[1]) < height * 0.02
                         and e.center[0] > el.center[0] and not is_ad(e)), None)
            if view is None:
                continue
            for handle, title in identities.items():
                if title and title_label in self._verified_title_variants(title) and all(k != handle for k, _ in matches):
                    matches.append((handle, view))
        return matches

    def _channel_result_matches(
        self, els: list[Element], identities: dict[str, str], *,
        filtered: bool = False, direct_only: bool = False, ocr: bool = False,
    ) -> list[tuple[str, Element]]:
        width, height = self.screen.size()
        sponsored_boxes = [
            el.bounds for el in els if el.area
            and any(label.startswith("sponsored") or label == "install"
                    for label in (strip_bidi(value).casefold() for value in (el.text, el.desc) if value))
        ]

        def inside_sponsored_box(el: Element) -> bool:
            x, y = el.center
            return any(x1 <= x <= x2 and y1 <= y <= y2 for x1, y1, x2, y2 in sponsored_boxes)

        candidates = []
        for el in els:
            if not el.enabled or not el.area or not height * 0.15 <= el.center[1] <= height * 0.85:
                continue
            if inside_sponsored_box(el):
                continue
            labels = [strip_bidi(label).casefold() for label in (el.text, el.desc) if label]
            if not labels:
                continue
            direct = any(label.startswith("go to channel ") for label in labels)
            if direct_only and (not direct or not el.clickable):
                continue
            if any(label.startswith(("subscribe", "sponsored", "action menu", "search")) or "play video" in label
                   or "play short" in label for label in labels):
                continue
            if not direct and not filtered:
                continue
            if not direct and not (
                (el.clickable and el.area >= width * height * 0.04)
                or (ocr and el.center[0] <= width * 0.72)
            ):
                continue
            handles = {norm_handle_strict(m.group(1)) for label in labels for m in _YT_HANDLE_RE.finditer(label)}
            for handle, title in identities.items():
                if handles and handle not in handles:
                    continue
                title_matches = any(self._matches_verified_channel_name(label, title) for label in labels)
                # A video caption can mention an allowlisted handle. Require a channel label or row metadata.
                handle_matches = handle in handles and (direct or title_matches or any(
                    label.strip() == f"@{handle}" or ("subscribers" in label and parse_duration_s(label) is None)
                    for label in labels
                ))
                if handle_matches or title_matches or (direct and f"go to channel {handle}" in labels):
                    candidates.append((handle, 0 if handle_matches else 1, el))
        matches = []
        for handle in identities:
            ranked = [(rank, el.bounds[1], el) for key, rank, el in candidates if key == handle]
            if ranked:
                matches.append((handle, min(ranked, key=lambda hit: hit[:2])[2]))
        if filtered:
            for handle, view in self._featured_channel_matches(els, identities):
                old = next((k for k, (key, _) in enumerate(matches) if key == handle), None)
                if old is None:
                    matches.append((handle, view))
                elif any(strip_bidi(label).casefold().startswith("go to channel ")
                         for label in (matches[old][1].text, matches[old][1].desc) if label):
                    matches[old] = (handle, view)      # the card's own button, not the small link in a video row
        return matches

    def _find_channel_results(
        self, identities: dict[str, str], filtered: bool, deadline: float,
    ) -> list[tuple[str, Element]]:
        width, height = self.screen.size()
        max_attempts = 6
        for attempt in range(max_attempts):
            if not self._seed_watch_left(deadline):
                break
            els = filter_app_elements(self.screen.elements())
            if (
                any(e.says("Video player") for e in els)
                and not any(e.resource_id.endswith(":id/search_query") for e in els)
                and hasattr(self.screen, "press_back")
            ):
                self.screen.press_back()
                self.driver.sleep(1.2)
                els = filter_app_elements(self.screen.elements())
                close_mini = next(
                    (e for e in els if e.enabled and e.says("Close minimized player")),
                    None,
                )
                if close_mini is not None and self.driver.safe_tap(close_mini):
                    self.driver.sleep(0.8)
                    els = filter_app_elements(self.screen.elements())
            can_scroll = attempt < max_attempts - 1 and hasattr(self.screen, "swipe_curve")
            expanding_sponsored_tops = [
                e.bounds[1]
                for e in els
                if e.area
                and e.bounds[1] >= height * 0.10
                and e.bounds[3] > height * 0.60
                and any(strip_bidi(v).casefold().startswith("sponsored") for v in (e.text, e.desc) if v)
            ]
            from .youtube_route import _safe_channel_row_target

            matches = [
                (handle, safe_el)
                for handle, el in self._channel_result_matches(els, identities, filtered=filtered)
                if (safe_el := _safe_channel_row_target(el, els)) is not None
            ]
            if can_scroll and expanding_sponsored_tops:
                # A Sponsored card above a lower channel row can expand downward into an Install/CTA bar.
                # Keep rows sitting above every tall Sponsored card (and rows above 0.60h).
                matches = [
                    (handle, el)
                    for handle, el in matches
                    if el.center[1] < height * 0.60
                    or not any(s_top < el.center[1] for s_top in expanding_sponsored_tops)
                ]
            elif filtered and (
                not matches
                or (not self._uses_guarded_screen() and all(e.says("View Channel") for _, e in matches))
            ):
                def read_ocr_matches(cur: list[Element]) -> list[tuple[str, Element]] | None:
                    hits = self._channel_result_matches(cur, identities, filtered=True, ocr=True)
                    return [
                        (handle, safe_el)
                        for handle, el in hits
                        if not el.says("View Channel")
                        and (safe_el := _safe_channel_row_target(el, cur)) is not None
                    ] or None

                ocr_matches, _, _ = self._with_optional_ocr(read_ocr_matches)
                if ocr_matches:
                    matches = ocr_matches
            if matches:
                return matches
            if not can_scroll:
                break
            self._scroll_channel_results(width, height)
        return []

    def _scroll_channel_results(self, width: int, height: int) -> None:
        self.screen.swipe_curve(self.driver.human.curve_swipe(
            (width * 0.5, height * 0.72), (width * 0.5, height * 0.28),
            width=width, height=height, duration_s=0.55,
        ))
        self.driver.sleep(1.5)

    def _channel_page(self) -> list[Element]:
        """The channel page, after it loaded. On a slow line it stays blank for many seconds, and a check of the
        blank page looked like a wrong channel (2026-12-27: The Money Guy Show)."""
        height = self.screen.size()[1]
        for _ in range(SLOW_LOAD_READS):
            page = filter_app_elements(self.screen.elements())
            if any((e.text or e.desc) and height * 0.12 <= e.center[1] <= height * 0.88 for e in page):
                return page
            self.driver.sleep(0.8)
        return filter_app_elements(self.screen.elements())

    def _verify_seed_channel(self, expected: str, title: str) -> str | None:
        height = self.screen.size()[1]
        page = self._channel_page()
        profile_tabs = [
            e for e in page if height * 0.08 <= e.bounds[1] <= height * 0.75
            and any(e.says(tab) for tab in ("Home", "Videos", "Shorts", "Live", "Playlists"))
        ]
        if not profile_tabs or any(e.says("filters") or e.resource_id.endswith(
            (":id/search_query", ":id/search_edit_text", ":id/chip_bar_container")
        ) for e in page):
            return None
        header_bottom = min(e.bounds[1] for e in profile_tabs)

        def read_header_handles(els: list[Element]) -> set[str] | None:
            header = [e for e in (*page, *els) if e.bounds[1] < header_bottom]
            return {norm_handle_strict(handle) for handle in _youtube_header_handles(header, height)} or None

        handles, els, used_ocr = self._with_optional_ocr(read_header_handles)
        if handles:
            if len(handles) != 1:
                return None
            found = next(iter(handles))
            if (
                used_ocr
                and expected
                and title
                and found != expected
                and len(found) == len(expected)
                and all(
                    a == b or {a, b} <= {"i", "l"} or {a, b} <= {"o", "0"}
                    for a, b in zip(found, expected)
                )
                and any(
                    self._matches_verified_channel_name(strip_bidi(v).casefold(), title)
                    for e in (*page, *els)
                    if e.bounds[1] < header_bottom
                    for v in (e.text, e.desc)
                    if v
                )
            ):
                return expected
            return found
        if self._is_nsf2_long_session() or os.environ.get(S11_GATE_REPAIRS_ENV) != "1":
            return None
        # Display titles can be copied. Reserve this fallback for opt-in probes.
        header = [e for e in (*page, *els) if 80 <= e.bounds[1] <= height * 0.60 and e.bounds[1] < header_bottom]
        target = SeedTarget(query="", handle=expected, verified_title=title)
        return self._match_hidden_handle_channel([*header, *profile_tabs], target, height)

    @staticmethod
    def _channel_shorts_tiles(
        els: list[Element], width: int, height: int, min_tile_top: float,
    ) -> list[Element]:
        from .youtube_route import _element_overlaps_protected, _is_protected_control

        miniplayer_boxes = [
            e.bounds for e in els
            if e.resource_id.endswith((":id/floaty_bar_controls_view", ":id/floaty_bar_time_bar_view"))
            or e.says("Minimized player")
        ]

        tiles: list[Element] = []
        for e in els:
            if not (e.enabled and e.clickable and is_safe_warmup_target(e)):
                continue
            if e.bounds[1] < min_tile_top or e.bounds[3] > height * 0.90:
                continue
            if any(e.says(tab) for tab in ("Shorts", "Videos", "Home", "Latest", "Popular", "Oldest")):
                continue
            low = f"{e.text} {e.desc}".casefold()
            if any(
                bad in low
                for bad in (
                    "play video",
                    "subscribe",
                    "description",
                    "more actions",
                    "action menu",
                    "join ",
                    "sponsored",
                    "install",
                    "download",
                    "minimized player",
                )
            ):
                continue
            if _is_protected_control(e) or _element_overlaps_protected(e, els):
                continue
            if any(
                e.bounds[0] < mb[2] and e.bounds[2] > mb[0] and e.bounds[1] < mb[3] and e.bounds[3] > mb[1]
                for mb in miniplayer_boxes
            ):
                continue
            tile_w = e.bounds[2] - e.bounds[0]
            tile_h = e.bounds[3] - e.bounds[1]
            is_play_short = "play short" in low and e.area >= width * height * 0.015
            is_portrait = (
                e.area >= width * height * 0.03
                and tile_h > tile_w
                and width * 0.22 <= tile_w <= width * 0.55
            )
            if is_play_short or is_portrait:
                tiles.append(e)
        tiles.sort(key=lambda e: (e.bounds[1], e.bounds[0]))
        return tiles

    def _matches_seed_creator(self, handle: str, title: str, creator: str, els: list[Element]) -> bool:
        """Strict creator verification for Shorts playback; never relaxes handle matching."""
        clean_creator = strip_bidi(creator).strip()
        if not clean_creator:
            return False
        _, height = self.screen.size()
        screen_handles = {
            norm_handle_strict(m.group(1))
            for e in els
            if height * 0.08 <= e.bounds[1] and e.bounds[3] <= height * 0.90
            for raw in (e.text, e.desc)
            for m in _YT_HANDLE_RE.finditer(_EMAIL_RE.sub("", strip_bidi(raw or "")))
        }
        if "@" in clean_creator:
            creator_handles = {norm_handle_strict(m.group(1)) for m in _YT_HANDLE_RE.finditer(clean_creator)}
            if not creator_handles:
                return False
            return all(handles_equal(h, handle) for h in creator_handles)
        if handles_equal(clean_creator, handle):
            return not screen_handles or all(handles_equal(h, handle) for h in screen_handles)
        if title and self._matches_verified_channel_name(clean_creator, title):
            return not screen_handles or all(handles_equal(h, handle) for h in screen_handles)
        return False

    def _watch_seed_channel_long_session(
        self,
        handle: str,
        title: str,
        deadline: float,
        *,
        verified_state: Nsf2VerifiedLoopState | None = None,
        seen_clips: set[str] | None = None,
    ) -> int:
        """Opt-in long-session flow: watch 10+ distinct real creator Shorts via chain + fresh grid pages + drift recovery."""
        width, height = self.screen.size()
        target_count = 1 if self.spec.test_mode else _NSF2_LONG_SESSION_TARGET_SHORTS
        if verified_state is None:
            verified_state = Nsf2VerifiedLoopState(self.driver, target=target_count)
        if seen_clips is None:
            seen_clips = set()

        def channel_tab(name: str, cur_els: list[Element] | None = None) -> Element | None:
            pool = filter_app_elements(self.screen.elements()) if cur_els is None else cur_els
            return next(
                (
                    e for e in pool
                    if e.enabled and height * 0.08 <= e.bounds[1] <= height * 0.72 and e.says(name)
                ),
                None,
            )

        def ensure_shorts_tab(cur_els: list[Element] | None = None) -> Element | None:
            tab = channel_tab("Shorts", cur_els)
            for _ in range(3):
                if tab is None:
                    return None
                if tab.selected:
                    return tab
                if not self.driver.safe_tap(tab):
                    return None
                self.driver.sleep(1.5)
                fresh = self._read_checked_elements()
                tab = channel_tab("Shorts", fresh)
            return tab if (tab is not None and tab.selected) else None

        shorts = ensure_shorts_tab()
        if shorts is None or not self._seed_watch_left(deadline) or verified_state.exhausted():
            return 0

        watched = 0
        tried_tiles: set[tuple[str, tuple[int, int, int, int]]] = set()
        last_page_fp: tuple[tuple[str, tuple[int, int, int, int]], ...] | None = None
        stale_scrolls = 0
        overlay_backs = 0
        max_non_niche_skips = 6
        non_niche_skips = 0

        for _ in range(40):
            if verified_state.exhausted() or self._seed_watch_left(deadline) <= 0:
                break
            els = self._read_checked_elements()
            if self._close_miniplayer(els):
                els = self._read_checked_elements()
            cur_shorts_tab = channel_tab("Shorts", els)
            if cur_shorts_tab is not None and not cur_shorts_tab.selected:
                cur_shorts_tab = ensure_shorts_tab(els)
                if cur_shorts_tab is None:
                    break
                els = self._read_checked_elements()
            elif cur_shorts_tab is None and not any(
                height * 0.08 <= e.bounds[1] <= height * 0.72 and any(e.says(tab) for tab in ("Videos", "Home", "Live"))
                for e in els
            ):
                if overlay_backs < 2:
                    overlay_backs += 1
                    self.screen.press_back()
                    self.driver.sleep(1.0)
                    continue
                break
            tab_bottom = max(
                (
                    e.bounds[3]
                    for e in els
                    if height * 0.08 <= e.bounds[1] <= height * 0.72
                    and (e.bounds[3] - e.bounds[1]) <= 220
                    and any(e.says(tab) for tab in ("Shorts", "Videos", "Home"))
                ),
                default=shorts.bounds[3],
            )
            min_tile_top = max(height * 0.16, tab_bottom)
            tiles = self._channel_shorts_tiles(els, width, height, min_tile_top)
            page_fp = tuple(((t.desc or t.text).strip().casefold(), t.bounds) for t in tiles)
            if last_page_fp is None:
                last_page_fp = page_fp

            next_tile = next(
                (t for t in tiles if ((t.desc or t.text).strip().casefold(), t.bounds) not in tried_tiles),
                None,
            )
            if next_tile is None:
                if not hasattr(self.screen, "swipe_curve") or self._seed_watch_left(deadline) <= 0:
                    break
                self._scroll_channel_results(width, height)
                new_els = self._read_checked_elements()
                new_tiles = self._channel_shorts_tiles(new_els, width, height, min_tile_top)
                new_fp = tuple(((t.desc or t.text).strip().casefold(), t.bounds) for t in new_tiles)
                if new_fp and new_fp != last_page_fp:
                    last_page_fp = new_fp
                    tried_tiles.clear()
                    stale_scrolls = 0
                    continue
                stale_scrolls += 1
                if stale_scrolls >= 2:
                    break
                continue

            tile_key = ((next_tile.desc or next_tile.text).strip().casefold(), next_tile.bounds)
            tried_tiles.add(tile_key)
            if not self.driver.safe_tap(next_tile):
                continue
            self.driver.sleep(1.8)
            self._skip_preroll_if_present()

            drift = SearchStreamDrift(
                window_size=_NSF2_LONG_SESSION_DRIFT_WINDOW,
                off_threshold=_NSF2_LONG_SESSION_DRIFT_OFF,
            )
            consec_non_creator = 0
            consec_seen = 0
            consec_ads = 0
            budget_exhausted = False
            for _ in range(max(25, verified_state.max_raw_attempts + 6)):
                if verified_state.exhausted() or self._seed_watch_left(deadline) <= 0:
                    break
                cur = self._wait_shorts_ready(self._read_checked_elements())
                cur, is_ad_frame = self._resolve_shorts_frame(cur)
                if cur is None:
                    if is_ad_frame and consec_ads < 3 and self._seed_watch_left(deadline) > 0:
                        consec_ads += 1
                        self.driver.swipe_next_feed_item()
                        continue
                    break
                consec_ads = 0
                creator, caption = self._extract_shorts_meta_with_ocr(cur)
                combined = f"{creator} {caption}".strip()
                sig = extract_niche_signals(
                    "youtube",
                    cur,
                    creator=creator,
                    caption=caption,
                    screen_size=self.screen.size(),
                )
                niche_text = sig.text or combined
                creator_ref = creator or sig.primary_handle
                is_ad = bool(_LITHO_AD_RE.search(combined))
                is_creator = bool(creator) and self._matches_seed_creator(handle, title, creator, cur)
                kind = "off" if is_ad else self.driver.clip_kind(niche_text, creator=creator_ref)
                if (
                    creator and caption
                    and not creators.is_niche(niche_text, self.driver.brand_ref(), creator_handle=creator_ref)
                ):
                    non_niche_skips += 1
                    if non_niche_skips >= max_non_niche_skips:
                        budget_exhausted = True
                        break
                    if self._seed_watch_left(deadline) <= 0:
                        break
                    self.driver.swipe_next_feed_item()
                    continue
                if is_ad and is_creator:
                    if consec_ads < 4 and self._seed_watch_left(deadline) > 0:
                        consec_ads += 1
                        self.driver.swipe_next_feed_item()
                        continue
                    break
                if is_ad or not is_creator or not caption or kind != "niche":
                    drift.record("off")
                    consec_non_creator += 1
                    if drift.should_leave() or consec_non_creator >= 2:
                        self.driver.emit({
                            "t": "seed_drift",
                            "app": "youtube",
                            "handle": handle,
                            "actual_creator": creator,
                            "kind": kind,
                            "off_in_window": drift.off_in_window,
                        })
                        break
                    if self._seed_watch_left(deadline) <= 0:
                        break
                    self.driver.swipe_next_feed_item()
                    continue

                clip_id = stable_target_id("youtube", creator, caption)
                if not clip_id:
                    break
                if clip_id in seen_clips or self.driver.has_watched_video(video_id=clip_id, creator=creator, title=caption):
                    consec_seen += 1
                    if consec_seen >= 2 or self._seed_watch_left(deadline) <= 0:
                        break
                    self.driver.swipe_next_feed_item()
                    continue
                consec_seen = 0

                min_s = 1.0 if self.spec.test_mode else 3.0
                avail = self._seed_watch_left(deadline)
                if avail < min_s:
                    budget_exhausted = True
                    break
                full = False
                try:
                    spent, full = self.driver.watch_niche_item(
                        cur, limit_s=avail, min_watch_s=min_s, keep_open=True,
                    )
                    item = self.driver.item
                    if spent > 0:
                        self.driver.videos_seen += 1
                    if full and item is not None:
                        seen_clips.add(clip_id)
                        self.driver.record_watched_video(video_id=clip_id, creator=creator, title=caption)
                        watched += 1
                        drift.record("niche")
                        consec_non_creator = 0
                        non_niche_skips = 0
                        self.driver.observe_niche_clip(
                            creator=creator_ref,
                            caption=caption,
                            niche_text=niche_text,
                            clip_id=clip_id,
                        )
                        self.driver.report_niche_video_discoveries(
                            creator=creator_ref,
                            title_or_caption=caption,
                            search_topic=sig.search_topic,
                        )
                        if self.spec.day_index > 1 and getattr(self.driver, "allow_writes", False) is True:
                            from .niche_writes import maybe_like_current_niche_item

                            maybe_like_current_niche_item(
                                self, cur, target_id=clip_id, author_handle=creator_ref or handle, caption=caption,
                            )
                        self.driver.emit({
                            "t": "seed_watch",
                            "app": "youtube",
                            "handle": handle,
                            "kind": "short",
                            "full_watch": True,
                            "length_source": item["len_src"],
                            "est_len_s": item["est_len_s"],
                            "watch_s": round(spent, 2),
                        })
                        if (not self._is_nsf2_long_session()) or bool(getattr(self.driver, "allow_writes", False)):
                            from .niche_writes import maybe_follow_inline_niche_creator, maybe_like_current_niche_item

                            write_author = creator_ref or handle
                            maybe_like_current_niche_item(
                                self, cur, target_id=clip_id, author_handle=write_author, caption=caption,
                            )
                            maybe_follow_inline_niche_creator(
                                self, cur, author_handle=write_author,
                            )
                finally:
                    self.driver.end_item()
                if full:
                    verified_state.record_full_watch()

                if verified_state.exhausted() or self._seed_watch_left(deadline) <= 0:
                    break
                self.driver.swipe_next_feed_item()

            self._back_to_channel(handle)
            if budget_exhausted or verified_state.exhausted():
                break
            ensure_shorts_tab()
        return watched

    def _watch_seed_channel(
        self,
        handle: str,
        title: str,
        deadline: float,
        *,
        max_long: int = 2,
        verified_state: Nsf2VerifiedLoopState | None = None,
        seen_clips: set[str] | None = None,
        allow_discoveries: bool = True,
    ) -> int:
        if self._is_nsf2_long_session():
            return self._watch_seed_channel_long_session(
                handle, title, deadline, verified_state=verified_state, seen_clips=seen_clips,
            )
        width, height = self.screen.size()
        watched = 0

        def channel_tab(name: str) -> Element | None:
            return next(
                (e for e in filter_app_elements(self.screen.elements())
                 if e.enabled and height * 0.08 <= e.bounds[1] <= height * 0.72 and e.says(name)),
                None,
            )

        can_subscribe = False

        def _watch_shorts_section() -> None:
            nonlocal watched, can_subscribe
            shorts = channel_tab("Shorts")
            if shorts is None or not self._seed_watch_left(deadline) or not (shorts.selected or self.driver.safe_tap(shorts)):
                return
            if not shorts.selected:
                self.driver.sleep(1.5)
            seen = set()
            shorts_watched = 0
            scrolled_shorts = False
            max_shorts = 1 if self.spec.test_mode else 3
            for index in range(1 if self.spec.test_mode else 6):
                if shorts_watched >= max_shorts or not self._seed_watch_left(deadline):
                    break
                els = filter_app_elements(self.screen.elements())
                tab_bottom = max(
                    (
                        e.bounds[3]
                        for e in els
                        if height * 0.08 <= e.bounds[1] <= height * 0.72
                        and (e.bounds[3] - e.bounds[1]) <= 220
                        and any(e.says(tab) for tab in ("Shorts", "Videos", "Home"))
                    ),
                    default=shorts.bounds[3],
                )
                min_tile_top = max(height * 0.16, tab_bottom)
                tiles = self._channel_shorts_tiles(els, width, height, min_tile_top)
                if index >= len(tiles) and not scrolled_shorts and not self.spec.test_mode and hasattr(self.screen, "swipe_curve"):
                    scrolled_shorts = True
                    self._scroll_channel_results(width, height)
                    els = filter_app_elements(self.screen.elements())
                    tiles = self._channel_shorts_tiles(els, width, height, min_tile_top)
                    tile_idx = 0
                else:
                    tile_idx = index - len(tiles) if scrolled_shorts and index >= len(tiles) else index
                if tile_idx < 0 or tile_idx >= len(tiles) or not self.driver.safe_tap(tiles[tile_idx]):
                    break
                self.driver.sleep(1.8)
                self._skip_preroll_if_present()
                cur = self._wait_shorts_ready(self._read_checked_elements())
                cur = self._ensure_shorts_playing(cur) or cur
                creator, caption = (
                    self._extract_shorts_meta_with_ocr(cur)
                    if self._uses_guarded_screen()
                    else self._extract_shorts_meta(cur)
                )
                key = creator, caption
                combined = f"{creator} {caption}".strip()
                sig = extract_niche_signals(
                    "youtube",
                    cur,
                    creator=creator,
                    caption=caption,
                    screen_size=self.screen.size(),
                )
                niche_text = sig.text or combined
                creator_ref = creator or sig.primary_handle
                is_ad = bool(_LITHO_AD_RE.search(combined)) or any(
                    _LITHO_AD_RE.search(strip_bidi(v))
                    for e in cur
                    for v in (e.text, e.desc)
                    if v
                )
                clip_is_niche = (not is_ad) and self.driver.clip_kind(niche_text, creator=creator_ref) == "niche"
                guarded_ok = (not is_ad) and (
                    not self._uses_guarded_screen()
                    or (
                        bool(creator)
                        and self._matches_seed_creator(handle, title, creator, cur)
                        and clip_is_niche
                    )
                )
                already_watched = bool(caption) and self.driver.has_watched_video(creator=creator, title=caption)
                if caption and key not in seen and not already_watched and guarded_ok and self._seed_playing(cur, shorts=True):
                    seen.add(key)
                    min_s = 1.0 if self.spec.test_mode else 3.0
                    avail = self._seed_watch_left(deadline)
                    if avail >= min_s:
                        try:
                            spent, full = self.driver.watch_niche_item(
                                cur, limit_s=avail, min_watch_s=min_s, keep_open=True,
                            )
                            item = self.driver.item
                            if spent > 0 and item is not None:
                                clip_tid = stable_target_id("youtube", creator, caption)
                                self.driver.record_watched_video(video_id=clip_tid, creator=creator, title=caption)
                                self.driver.videos_seen += 1
                                watched += 1
                                shorts_watched += 1
                                self.driver.emit({
                                    "t": "seed_watch", "app": "youtube", "handle": handle,
                                    "kind": "short", "full_watch": full,
                                    "length_source": item["len_src"],
                                    "est_len_s": item["est_len_s"],
                                    "watch_s": round(spent, 2),
                                })
                                can_subscribe |= (
                                    not can_subscribe and full and clip_is_niche and self.spec.day_index > 1
                                    and self.driver.remaining("subscribes") > 0 and self.driver.can_write("subscribe")
                                )
                                if clip_is_niche:
                                    self.driver.observe_niche_clip(
                                        creator=creator_ref,
                                        caption=caption,
                                        niche_text=niche_text,
                                        clip_id=clip_tid,
                                    )
                                    if allow_discoveries:
                                        self.driver.report_niche_video_discoveries(
                                            creator=creator_ref,
                                            title_or_caption=caption,
                                            search_topic=sig.search_topic,
                                        )
                                    if full:
                                        from .niche_writes import (
                                            maybe_follow_inline_niche_creator,
                                            maybe_like_current_niche_item,
                                        )

                                        write_author = creator_ref or handle
                                        maybe_like_current_niche_item(
                                            self, cur, target_id=clip_tid, author_handle=write_author, caption=caption,
                                        )
                                        maybe_follow_inline_niche_creator(
                                            self, cur, author_handle=write_author,
                                        )
                        finally:
                            self.driver.end_item()
                self._back_to_channel(handle)

        def _reveal_long_controls(cur_els: list[Element]) -> list[Element]:
            if self._seed_playing(cur_els, shorts=False):
                return cur_els
            if any(e.resource_id.endswith((":id/search_query", ":id/search_edit_text")) for e in cur_els):
                return cur_els
            # If the long-form player opened paused, tap Play once to start playback.
            long_pp_ids = (":id/play_pause_button", ":id/player_control_play_pause_replay_button")
            play_btn = next(
                (
                    e for e in cur_els
                    if e.enabled and e.resource_id.endswith(long_pp_ids) and e.says("Play video")
                ),
                None,
            )
            if play_btn is not None and self.driver.safe_tap(play_btn):
                self.driver.sleep(0.6)
                cur_els = self._read_checked_elements()
                if self._seed_playing(cur_els, shorts=False):
                    return cur_els
            player_box = next(
                (
                    e for e in cur_els
                    if e.area > 0
                    and (
                        e.says("Video player")
                        or e.resource_id.endswith((
                            ":id/watch_player",
                            ":id/player_view",
                            ":id/player_fragment_container",
                            ":id/youtube_controls_overlay",
                        ))
                    )
                ),
                None,
            )
            has_channel_tabs = any(
                height * 0.08 <= e.bounds[1] <= height * 0.72 and e.says("Videos")
                for e in cur_els
            )
            has_watch_surface = player_box is not None or (
                not has_channel_tabs
                and any(
                    e.resource_id.endswith((
                        ":id/next_gen_watch_layout",
                        ":id/next_gen_watch_container",
                        ":id/watch_while_time_bar_view",
                    ))
                    or e.says("Minimize")
                    or e.says("Collapse")
                    or e.says("Enter fullscreen")
                    for e in cur_els
                )
            )
            if not has_watch_surface:
                return cur_els
            tap_xy = getattr(self.screen, "tap_xy", None)
            if callable(tap_xy):
                if player_box is not None:
                    # Tap off-center (25% width) so we reveal the HUD without hitting a centered Pause button.
                    tx = player_box.bounds[0] + max(40, int((player_box.bounds[2] - player_box.bounds[0]) * 0.25))
                    ty = (player_box.bounds[1] + player_box.bounds[3]) // 2
                else:
                    tx, ty = int(width * 0.25), int(height * 0.18)
                tap_xy(tx, ty)
            elif player_box is not None:
                self.driver.safe_tap(player_box)
            else:
                return cur_els
            self.driver.sleep(0.6)
            after = self._read_checked_elements()
            play_after = next(
                (
                    e for e in after
                    if e.enabled and e.resource_id.endswith(long_pp_ids) and e.says("Play video")
                ),
                None,
            )
            if play_after is not None and self.driver.safe_tap(play_after):
                self.driver.sleep(0.6)
                after = self._read_checked_elements()
            return after

        def _watch_videos_section() -> None:
            nonlocal watched
            videos = channel_tab("Videos")
            if not (max_long and videos is not None and self._seed_watch_left(deadline) > 45.0):
                return
            if not (videos.selected or self.driver.safe_tap(videos)):
                return
            if not videos.selected:
                self.driver.sleep(1.5)
            if getattr(self.driver, "watch_variety_deep_scroll", True):
                deep_swipes = plan_deep_scrolls(self.driver.variety_rng, test_mode=self.spec.test_mode, min_swipes=1, max_swipes=2)
                if deep_swipes:
                    scroll_surface_deeper(self.driver, self.screen, swipes=deep_swipes, pause_s=1.2)
            long_target = 1 if self.spec.test_mode else max_long
            long_watched = 0
            tried_cards: set[str] = set()
            max_tries = 1 if self.spec.test_mode else min(5, long_target + 2)
            for index in range(max_tries):
                if long_watched >= long_target:
                    break
                remaining = self._seed_watch_left(deadline)
                if remaining <= (45.0 if long_watched else 0.0):
                    break
                els = self._read_checked_elements()
                cards = self._video_cards(els, width, height)
                cards = [
                    card for card in cards
                    if "members only" not in f"{card.text} {card.desc}".casefold()
                    and f"{card.text} {card.desc}".strip() not in tried_cards
                ]
                if not cards:
                    self.driver.swipe_next_feed_item()
                    els = self._read_checked_elements()
                    cards = self._video_cards(els, width, height)
                    cards = [
                        card for card in cards
                        if "members only" not in f"{card.text} {card.desc}".casefold()
                        and f"{card.text} {card.desc}".strip() not in tried_cards
                    ]
                cards = select_diverse_candidates(
                    cards,
                    watched_memory=self.driver.watched_memory,
                    brand=self.driver.watched_brand_key(),
                    platform="youtube",
                    label_fn=lambda c: f"{c.text} {c.desc}".strip(),
                    rng=self.driver.variety_rng,
                    now=self.driver.wall_clock(),
                    test_mode=self.spec.test_mode,
                )
                if not cards or not self.driver.safe_tap(cards[0]):
                    log.info("youtube seed Videos tab (%s): cards=%d index=%d", handle, len(cards), index)
                    break
                picked_label = f"{cards[0].text} {cards[0].desc}".strip()
                tried_cards.add(picked_label)
                self.driver.sleep(2.0)
                self._skip_preroll_if_present()
                cur = self._read_checked_elements()
                cur = _reveal_long_controls(cur)
                if not self._seed_playing(cur, shorts=False):
                    sample = [
                        (e.resource_id.rsplit("/", 1)[-1], (e.desc or "")[:40], (e.text or "")[:40], e.bounds)
                        for e in cur
                        if (e.desc or e.text or "play" in e.resource_id or "pause" in e.resource_id or "time_bar" in e.resource_id)
                        and e.bounds[1] <= int(height * 0.45)
                    ][:16]
                    log.info("youtube seed Videos tab (%s): long-form player not confirmed playing; controls=%s", handle, sample)
                    self._back_to_channel(handle)
                    continue
                parsed = parse_duration_s(picked_label)
                want = 6.0 if self.spec.test_mode else plan_long_watch_s(self.driver.rng, parsed)
                remaining = self._seed_watch_left(deadline)
                dwell = min(want, max(0.0, remaining))
                if dwell > 0:
                    self.driver.begin_item("niche", est_len_s=parsed, len_src="ui" if parsed else "", long_form=True)
                    self._watch_seed_item(handle, dwell, short=False)
                    self.driver.record_watched_video(creator=handle, title=picked_label, card_label=picked_label)
                    watched += 1
                    long_watched += 1
                self._back_to_channel(handle)

        if self.spec.day_index <= 1 and max_long > 0:
            _watch_videos_section()
            _watch_shorts_section()
        else:
            _watch_shorts_section()
            if can_subscribe:
                self._subscribe_seed_channel(handle, title)
            _watch_videos_section()
        return watched

    def _watch_seed_item(self, handle: str, dwell: float, *, short: bool, allow_subscribe: bool = False) -> bool:
        item = self.driver.item
        assert item is not None
        try:
            spent = self.driver.watch_slice_loop(dwell)
            self.driver.videos_seen += 1
            full = short and spent >= item["est_len_s"]
            self.driver.emit({
                "t": "seed_watch", "app": "youtube", "handle": handle,
                "kind": "short" if short else "long", "full_watch": full,
                "length_source": item["len_src"], "watch_s": round(spent, 2),
            })
            return (
                allow_subscribe and full and self.spec.day_index > 1
                and self.driver.remaining("subscribes") > 0 and self.driver.can_write("subscribe")
            )
        finally:
            self.driver.end_item()

    def _subscribe_seed_channel(self, handle: str, title: str) -> None:
        height = self.screen.size()[1]
        els = filter_app_elements(self.screen.elements())
        home = next((e for e in els if e.enabled and height * 0.08 <= e.bounds[1] <= height * 0.72
                     and e.says("Home")), None)
        if home is not None and self.driver.safe_tap(home):
            self.driver.sleep(1.0)
            els = filter_app_elements(self.screen.elements())
        sub_btn, already = find_profile_follow_button(els, platform="youtube")
        key = f"handle:@{handle}"
        if (not already and sub_btn is not None and not self.driver.has_engaged("subscribe", key)
                and self._verify_seed_channel(handle, title) == handle and self.driver.safe_tap(sub_btn)):
            self.driver.sleep(1.2)
            self.driver.emit_engagement("subscribe", key, target_kind="channel", author_handle=handle)

    def _skip_preroll_if_present(self) -> None:
        max_loops = 3 if self.spec.test_mode else 8
        for _ in range(max_loops):
            els = filter_app_elements(self.screen.elements())
            skip = (
                next(
                    (
                        e for e in els
                        if e.enabled and e.clickable
                        and e.resource_id.endswith((":id/skip_ad_button", ":id/skip_ad_button_text"))
                    ),
                    None,
                )
                or find_exact(els, "Skip")
                or find(els, "Skip ad")
                or find(els, "Skip Ads")
            )
            if skip is not None and skip.enabled:
                self.driver.sleep(1.0)
                self.driver.safe_tap(skip)
                self.driver.sleep(1.0)
                return
            player_el = next(
                (
                    e for e in els
                    if e.area > 0
                    and (
                        e.says("Video player")
                        or e.resource_id.endswith((":id/watch_player", ":id/player_view", ":id/player_fragment_container"))
                    )
                ),
                None,
            )
            player_bottom = (player_el.bounds[3] + 40) if player_el is not None else None
            has_ad = any(
                e.resource_id.endswith((":id/ad_progress_text", ":id/ad_countdown", ":id/ad_badge", ":id/skip_ad_button"))
                or (
                    (player_bottom is None or e.bounds == (0, 0, 0, 0) or e.bounds[1] <= player_bottom)
                    and any(
                        tok in f"{e.text} {e.desc}".lower()
                        for tok in ("sponsored", "visit advertiser", "skip in ", "ad ·", "ad •", "skip ad")
                    )
                )
                for e in els
            )
            if has_ad:
                self.driver.sleep(2.0)
            else:
                return

    def _open_shorts_tab(self) -> bool:
        els = filter_app_elements(self.screen.elements())
        _, height = self.screen.size()
        shorts_tab = next(
            (e for e in els if e.enabled and e.bounds[1] > height * 0.85 and e.says("Shorts")),
            None,
        )
        if shorts_tab is None or not self.driver.safe_tap(shorts_tab):
            return False
        self.driver.sleep(2.5)
        return True

    def _feed_watch_left(self, target: float) -> float:
        remaining = max(0.0, target - self.driver.watch_s)
        stats = self.driver.watch_stats()
        niche = stats["niche_watch_s"]
        if not self.spec.seed_and_steer or not niche:
            return remaining
        # Once there is verified niche watch time, keep non-niche watches
        # within its 20% share of the session. Swipes can still find new items.
        non_niche = stats["total_watch_s"] - niche
        return max(0.0, min(remaining, niche / 4 - non_niche))

    def _visit_feed_channel(self, els: list[Element], creator: str) -> bool:
        handle = norm_handle_strict(creator)
        if not handle or handle in self._feed_channels or self.driver.is_own_handle(handle):
            return False
        seed = platform_seed_allowlist(self.driver.brand_ref(), "youtube").get(handle)
        if seed is None or not self._seed_playing(els, shorts=True):
            return False
        deadline = self.driver.clock() + 135.0
        if self._seed_watch_left(deadline) < 12.0:
            return False
        title = seed.get("verified_title", "")
        height = self.screen.size()[1]
        link = next((
            e for e in els if e.enabled and e.clickable and height * 0.5 <= e.center[1] <= height * 0.92
            and (e.says(creator) or e.says(f"Channel {creator}") or e.says(f"Go to channel {title}"))
        ), None)
        if link is None or not self.driver.safe_tap(link):
            return False
        self._feed_channels.add(handle)
        self.driver.end_item()
        self.driver.search_plan.clear_active_query()
        self.driver.sleep(1.5)
        if self._verify_seed_channel(handle, title) == handle:
            max_long = int(not any(e.says("Shorts") and e.bounds[1] < height * 0.72
                                   for e in filter_app_elements(self.screen.elements())))
            self._watch_seed_channel(handle, title, deadline, max_long=max_long, allow_discoveries=False)
        for _ in range(5):
            current = filter_app_elements(self.screen.elements())
            if self._seed_playing(current, shorts=True):
                return True
            bottom = next((e for e in current if e.enabled and e.says("Shorts") and e.bounds[1] > height * 0.85), None)
            if bottom is not None:
                if not bottom.selected:
                    self._open_shorts_tab()
                return True
            self.screen.press_back()
            self.driver.sleep(1.0)
        return True

    def _shorts_loop(self, total_target_s: float) -> None:
        self.driver.search_plan.clear_active_query()
        if not self._open_shorts_tab():
            return
        skip_streak = 0
        off_streak = 0
        re_searches = 0
        watched_skip_streak = 0
        profile_visits = 0
        last_feed_key = ""
        seen_shorts_keys: set[str] = set()
        unseeded_skips = 0

        for _ in range(120):
            if self.driver.watch_s >= total_target_s:
                break
            raw_els = self.screen.elements()
            self.driver.check_environment(raw_els)
            if getattr(self.driver, "recovered_focus", False):
                raw_els = self.screen.elements()
            app_els = self._wait_shorts_ready(filter_app_elements(raw_els))
            creator, title = self._extract_shorts_meta_with_ocr(app_els)
            ocr_cached = getattr(self, "_last_shorts_ocr_els", None)
            if ocr_cached:
                app_els = ocr_cached
            if "sponsored" in f"{creator} {title}".lower():
                self.driver.begin_item("ad", mode="ad")
                ad_dwell = 1.2 if self.spec.test_mode else 3.0
                self.driver.watch_slice_loop(min(ad_dwell, self._feed_watch_left(total_target_s)))
                self.driver.videos_seen += 1
                self.driver.swipe_next_feed_item()
                continue
            if is_own_account(creator, self._own_handles()):
                self.driver.swipe_next_feed_item()
                continue
            pre_feed_key = f"{norm_handle(creator)}|{' '.join(title.lower().split())}"
            if (
                getattr(self.driver, "skip_watched_in_feed", True)
                and (creator or title)
                and pre_feed_key != last_feed_key
                and watched_skip_streak < MAX_CONSECUTIVE_WATCHED_SKIPS
                and self.driver.has_watched_video(creator=creator, title=title)
            ):
                watched_skip_streak += 1
                self.driver.swipe_next_feed_item()
                continue
            watched_skip_streak = 0

            combined = f"{creator} {title}".strip()
            live_enrich = isinstance(self.phone, AdbPhone) and not self.spec.test_mode
            enrich_kw: dict[str, Any] = {
                "brand": self.driver.brand_ref(),
                "creator": creator,
                "caption": title,
                "extra_keywords": self.spec.niche_keywords,
                "learned_handles": self.driver._learned_handles,
                "sleep": self.driver.sleep,
                "allow_tap_expand": False,
                "allow_ocr": live_enrich,
                "allow_image_check": None if live_enrich else False,
                "deadline": self.spec.must_finish_by,
                "now": self.driver.wall_clock,
                "expected_user": self.spec.user,
                "expected_package": self.driver.app_package or None,
            }
            _enrich_params = inspect.signature(enrich_feed_niche).parameters
            if "raw_elements" in _enrich_params or any(
                p.kind is inspect.Parameter.VAR_KEYWORD for p in _enrich_params.values()
            ):
                enrich_kw["raw_elements"] = raw_els
            enriched = enrich_feed_niche("youtube", self.screen, app_els, **enrich_kw)
            app_els = enriched.elements
            creator = enriched.creator or creator
            title = enriched.caption or title
            combined = f"{creator} {title}".strip()
            sig = enriched.signals
            niche_text = sig.text or combined
            creator_ref = creator or sig.primary_handle
            if "sponsored" in combined.lower():
                self.driver.begin_item("ad", mode="ad")
                ad_dwell = 1.2 if self.spec.test_mode else 3.0
                self.driver.watch_slice_loop(min(ad_dwell, self._feed_watch_left(total_target_s)))
                self.driver.videos_seen += 1
                self.driver.swipe_next_feed_item()
                continue
            if is_own_account(creator_ref, self._own_handles()) or is_own_account(creator, self._own_handles()):
                self.driver.swipe_next_feed_item()
                continue
            img_reason = enriched.reason if enriched.source == "local_image" else ""
            img_dhash = enriched.image_dhash if enriched.source == "local_image" else ""
            kind = self.driver.clip_kind(niche_text, creator=creator_ref, ocr_text=sig.ocr_text, image_reason=img_reason)
            matched = kind == "niche"
            off_item = kind == "off"
            if matched:
                min_s = 1.0 if self.spec.test_mode else 3.0
                lim = (total_target_s - self.driver.watch_s) if (self.spec.seed_and_steer or self.spec.test_mode) else None
                watch_s, _ = self.driver.watch_niche_item(
                    app_els, limit_s=lim, min_watch_s=min_s, keep_open=True, image_reason=img_reason,
                )
                if watch_s <= 0:
                    break
                is_skip = False
            else:
                item = self.driver.begin_item(
                    kind, texts=[f"{e.text} {e.desc}" for e in app_els], image_reason=img_reason,
                )
                plan = plan_item_watch(
                    self.driver.rng, kind=kind, est_len_s=item["est_len_s"], skip_streak=skip_streak,
                    test_mode=self.spec.test_mode,
                )
                item["mode"] = plan.mode
                watch_s, is_skip = plan.watch_s, plan.is_skip
                if self.spec.seed_and_steer:
                    if kind in {"off", "unknown"}:
                        item["mode"] = "quick_skip"
                        is_skip = True
                        available = self._feed_watch_left(total_target_s)
                        watch_s = min(self.driver.rng.uniform(1.5, 3.0), available) if available >= 1.5 else 0.0
                    else:
                        watch_s = min(watch_s, total_target_s - self.driver.watch_s)
                elif self.spec.test_mode:
                    watch_s = min(watch_s, max(1.0, total_target_s - self.driver.watch_s))
                watch_s = self.driver.watch_slice_loop(watch_s)
            self.driver.videos_seen += 1
            if off_item:
                self.driver.off_niche_videos += 1
                off_streak += 1
            elif matched:
                off_streak = 0
            skip_streak = skip_streak + 1 if is_skip else 0
            unseeded_skips = unseeded_skips + 1 if is_skip and not matched else 0
            if self.spec.seed_and_steer and not self._seeded and unseeded_skips >= MAX_UNSEEDED_SKIPS:
                # No seed channel was found, so the feed cannot turn to the niche. Endless 2 s skips look like a bot.
                log.warning("youtube warmup: %d skips in a row without a seed channel; ending the session", unseeded_skips)
                self.driver.emit({"t": "info", "name": "unseeded_feed_stop", "app": "youtube", "skips": unseeded_skips})
                break

            if not matched and watch_s <= 3.0:
                fresh_els = app_els
                obs_els = app_els
                f_creator, f_title = creator, title
                same_creator = True
                fresh_sig = sig
            else:
                fresh_els = filter_app_elements(self.screen.elements())
                f_creator, f_title = self._extract_shorts_meta_with_ocr(fresh_els)
                obs_els = getattr(self, "_last_shorts_ocr_els", None) or fresh_els
                same_creator = not norm_handle(creator) or not norm_handle(f_creator) or norm_handle(creator) == norm_handle(f_creator)
                creator = f_creator or creator
                raw_fresh_sig = extract_niche_signals(
                    "youtube",
                    fresh_els,
                    creator=creator,
                    caption=f_title,
                    screen_size=self.screen.size(),
                )
                fresh_sig = merge_niche_signals(sig, raw_fresh_sig) if same_creator else raw_fresh_sig
                title = fresh_sig.caption or f_title or (title if same_creator else "")
            combined = f"{creator} {title}".strip()
            feed_key = f"{norm_handle(creator)}|{' '.join(title.lower().split())}"
            if combined and feed_key not in seen_shorts_keys:
                seen_shorts_keys.add(feed_key)
                self.driver.emit(
                    {
                        "t": "feed_item",
                        "app": "youtube",
                        "creator": creator,
                        "caption": title,
                        "after_seed": self._seeded,
                    }
                )
            from .organic_feed import observe_organic_feed_item

            post_img_reason = img_reason if same_creator else ""
            post_img_dhash = img_dhash if same_creator else ""
            observe_organic_feed_item(
                self.driver,
                platform="youtube",
                elements=obs_els,
                creator=f_creator,
                caption=f_title,
                screen_size=self.screen.size(),
                image_reason=post_img_reason,
                image_dhash=post_img_dhash,
            )
            fresh_niche_text = fresh_sig.text or combined
            fresh_creator_ref = creator or fresh_sig.primary_handle
            matched = bool(post_img_reason) or self.driver.is_niche_text(
                fresh_niche_text, creator=fresh_creator_ref, ocr_text=fresh_sig.ocr_text,
            )
            tid = stable_target_id("youtube", creator, title)
            last_feed_key = feed_key
            is_own_fresh = (
                self.driver.is_own_handle(creator)
                or self.driver.is_own_handle(f_creator)
                or self.driver.is_own_handle(fresh_creator_ref)
            )
            if not is_skip and watch_s > 0 and (creator or title):
                self.driver.record_watched_video(video_id=tid, creator=creator, title=title)
            if matched and tid and not is_own_fresh:
                self.driver.observe_niche_clip(
                    creator=fresh_creator_ref,
                    caption=title,
                    niche_text=fresh_niche_text,
                    clip_id=tid,
                    ocr_text=fresh_sig.ocr_text,
                )
                self.driver.report_niche_video_discoveries(
                    creator=fresh_creator_ref,
                    title_or_caption=title,
                    search_topic=fresh_sig.search_topic,
                )
            if (
                not is_own_fresh
                and not self._is_nsf2_long_session()
                and not is_skip
                and (matched or not self.spec.niche_keywords)
                and self.driver.watch_s >= self.spec.engage_after_s
            ):
                if tid:
                    self._maybe_engage_shorts(
                        fresh_els, tid, creator, title, max(1.0, (total_target_s - self.driver.watch_s) / AVG_FEED_ITEM_S)
                    )

            if (not is_own_fresh and self.spec.seed_and_steer and matched and self.driver.niche_watch_share() < 0.85
                    and self._visit_feed_channel(fresh_els, creator)):
                self.driver.swipe_next_feed_item()
                continue
            if (
                not is_own_fresh
                and not self._is_nsf2_long_session()
                and matched
                and should_visit_niche_profile(
                    self.driver, visits_done=profile_visits, max_visits=1, watch_left_s=total_target_s - self.driver.watch_s,
                )
                and open_youtube_channel_older_upload(
                    self, fresh_els, creator, watch_left_s=total_target_s - self.driver.watch_s,
                )
            ):
                profile_visits += 1
                self.driver.swipe_next_feed_item()
                continue

            if (
                not self.spec.search_stream
                and not (self._is_nsf2_long_session() and self._nsf2_search_used)
                and off_streak >= 5
                and re_searches < 2
                and self.driver.watch_s < total_target_s
            ):
                may_reseed = self.spec.seed_and_steer and self.driver.niche_search_left() and live_search_allowed(
                    self.phone, "youtube", ledger_path=self.driver.search_ledger_path, now=self.driver.wall_clock(),
                )[0]
                if may_reseed:
                    re_searches += 1
                    off_streak = 0
                    self._return_to_home()
                    self._run_seed_phase()
                    if not self._open_shorts_tab():
                        break
                    continue
                if not self.spec.seed_and_steer and self.driver.niche_search_left():
                    re_q = self.driver.next_planned_query(for_re_search=True)
                    if re_q:
                        re_searches += 1
                        off_streak = 0
                        self.poster._back_to_feed()
                        self._search_and_watch_long(total_target_s, query_override=re_q)
                        if not self._open_shorts_tab():
                            break
                        continue

            if self.driver.watch_s < total_target_s:
                if self.spec.seed_and_steer or not self.driver.maybe_scroll_back():
                    self.driver.swipe_next_feed_item()

    def _run_randomized_engage(self, els: list[Element], tid: str, creator: str, title: str, est_left: float, *, is_shorts: bool) -> None:
        if not tid or self.driver.is_own_handle(creator):
            return
        actions = [
            lambda cur: self._like_if_due(cur, tid, creator, title, est_left),
            lambda cur: self._subscribe_if_due(cur, creator, est_left),
            lambda cur: self._comment_or_read(cur, tid, creator, title, est_left, is_shorts=is_shorts),
        ]
        if not self.spec.test_mode:
            self.driver.rng.shuffle(actions)
        cur = els
        for idx, step_fn in enumerate(actions):
            if idx > 0:
                if is_shorts:
                    from .niche_writes import _author_matches, _extract_live_author, _read_live_write_elements

                    cur, _ = _read_live_write_elements(self, els, "youtube")
                    if not cur or not _author_matches(creator, _extract_live_author(self, cur, "youtube")):
                        break
                else:
                    cur = filter_app_elements(self.screen.elements())
            step_fn(cur)

    def _maybe_engage_watch(self, els: list[Element], tid: str, creator: str, title: str, est_left: float) -> None:
        self._run_randomized_engage(els, tid, creator, title, est_left, is_shorts=False)

    def _maybe_engage_shorts(self, els: list[Element], tid: str, creator: str, title: str, est_left: float) -> None:
        self._run_randomized_engage(els, tid, creator, title, est_left, is_shorts=True)

    def _like_if_due(self, els: list[Element], tid: str, creator: str, title: str, est_left: float) -> None:
        l_owed = self.driver.remaining("likes")
        if l_owed <= 0 or self.driver.has_engaged("like", tid):
            return
        like_btn = self._find_video_like(els)
        if like_btn is None:
            return
        cur_item = getattr(self.driver, "item", None)
        item_ok_for_backfill = cur_item is None or (
            isinstance(cur_item, dict)
            and cur_item.get("kind") == "niche"
            and cur_item.get("mode") != "quick_skip"
        )
        if is_already_liked(like_btn) and item_ok_for_backfill:
            self.driver.emit_engagement("like", tid, author_handle=norm_handle(creator), backfill=True)
            return
        if self.driver.rng.random() >= niche_like_probability(self.driver, l_owed, est_left):
            return
        if self.driver.can_write("like") and self.driver.safe_tap(like_btn):
            self.driver.emit_engagement("like", tid, author_handle=norm_handle(creator), niche=title[:80])

    @staticmethod
    def _find_video_like(els: list[Element]) -> Element | None:
        return next(
            (
                e for e in els
                if e.enabled
                and "dislike" not in f"{e.desc} {e.text}".lower()
                and (
                    any(k in f"{e.desc} {e.text}".lower() for k in ("like this video", "unlike", "remove like", "liked"))
                    or e.says("Like")
                )
            ),
            None,
        )
    def _subscribe_if_due(self, els: list[Element], creator: str, est_left: float) -> None:
        sub_owed = self.driver.remaining("subscribes")
        ch_key = norm_handle(creator)
        if sub_owed <= 0 or not ch_key or self.driver.has_engaged("subscribe", f"handle:@{ch_key}"):
            return
        if self.driver.rng.random() >= action_probability(sub_owed, est_left, self.spec.test_mode):
            return
        if find_exact(els, "Subscribed") is not None:
            self.driver.emit_engagement(
                "subscribe", f"handle:@{ch_key}", target_kind="channel", author_handle=ch_key, backfill=True
            )
            return
        if not self.driver.can_write("subscribe"):
            return
        sub_btn = next(
            (
                e for e in els
                if e.enabled and (e.says("Subscribe") or (e.desc or "").strip().lower().startswith("subscribe to "))
            ),
            None,
        )
        if sub_btn is not None and self.driver.safe_tap(sub_btn):
            self.driver.sleep(1.2)
            self.driver.emit_engagement(
                "subscribe", f"handle:@{ch_key}", target_kind="channel", author_handle=ch_key
            )

    def _comment_or_read(self, els: list[Element], tid: str, creator: str, title: str, est_left: float, *, is_shorts: bool) -> None:
        c_owed = self.driver.remaining("comments")
        commented = False
        if c_owed > 0 and (title or "").strip() and not self.driver.has_engaged("comment", tid):
            if self.driver.rng.random() < action_probability(
                c_owed, est_left, self.spec.test_mode
            ) and self.driver.can_write("comment"):
                text = self.driver.request_comment(title, creator)
                if text and self._post_comment(els, text):
                    self.driver.emit_engagement("comment", tid, author_handle=norm_handle(creator), niche=title[:80], text=text)
                    commented = True
        if not commented and should_read_comments(self.driver.rng, self.spec.test_mode):
            btn = self._find_comments_button(els)
            if btn is not None and self.driver.safe_tap(btn):
                self.driver.sleep(1.5)
                self.driver.scroll_comment_sheet()
                if self.driver.try_comment_like():
                    width, height = self.screen.size()
                    c_els = filter_app_elements(self.screen.elements())
                    heart = next(
                        (
                            e
                            for e in c_els
                            if e.enabled
                            and e.clickable
                            and height * 0.30 <= e.bounds[1] <= height * 0.88
                            and "dislike" not in f"{e.desc} {e.text}".lower()
                            and (
                                "like this comment" in f"{e.desc} {e.text}".lower()
                                or "like comment" in f"{e.desc} {e.text}".lower()
                                or (e.bounds[0] < width * 0.45 and e.says("Like"))
                            )
                        ),
                        None,
                    )
                    if heart is not None and self.driver.safe_tap(heart):
                        self.driver.note_comment_like()
                        self.driver.sleep(0.5)
                self.screen.press_back()
                self.driver.sleep(1.0)
                self.driver.comments_read += 1

    @staticmethod
    def _find_comments_button(els: list[Element]) -> Element | None:
        return next(
            (
                e for e in els
                if e.enabled and any(k in f"{e.desc} {e.text}".lower() for k in ("view comments", "comments"))
            ),
            None,
        )

    def _post_comment(self, els: list[Element], text: str) -> bool:
        btn = self._find_comments_button(els)
        if btn is not None:
            self.driver.safe_tap(btn)
            self.driver.sleep(1.8)
        sheet = filter_app_elements(self.screen.elements())
        box = find(sheet, "Add a comment") or find(sheet, "comment")
        if box is None:
            return False
        self.driver.safe_tap(box)
        self.driver.sleep(0.5)
        self.screen.set_text(text)
        self.driver.sleep(0.8)
        after = filter_app_elements(self.screen.elements())
        send = find_exact(after, "Send") or find_exact(after, "Comment") or find(after, "Send")
        if send is None:
            self.screen.press_back()
            return False
        self.driver.safe_tap(send)
        self.driver.sleep(2.0)
        posted = comment_appears_in_sheet(self.screen.elements(), text, self.screen.size()[1])
        self.screen.press_back()
        self.driver.sleep(1.0)
        return posted

    def _extract_watch_meta(self, els: list[Element]) -> tuple[str, str]:
        _, height = self.screen.size()
        texts = [
            (e.text or e.desc or "").strip()
            for e in els
            if height * 0.25 <= e.bounds[1] <= height * 0.65 and (e.text or e.desc or "").strip()
        ]
        skip = {"subscribe", "subscribed", "share", "download", "save", "like", "dislike", "comments"}
        clean = [t for t in texts if t.lower() not in skip and not re.fullmatch(r"\d+(?:\.\d+)?[KMB]?", t)]
        title = clean[0] if clean else ""
        creator = next((t for t in clean[1:] if len(t) <= 45), "")
        return title, creator

    _SHORTS_META_IGNORE = frozenset({
        "please wait",
        "tap to watch live",
        "vpn on.",
        "ringer silent.",
        "live",
        "comment...",
        "subscribe",
        "subscribed",
        "like",
        "dislike",
        "comments",
        "share",
        "remix",
        "home",
        "shorts",
        "create",
        "you",
    })

    @staticmethod
    def _is_server_error_screen(els: list[Element]) -> bool:
        for e in els:
            if e.resource_id.endswith(":id/error_full_view"):
                return True
            if e.resource_id.endswith(":id/error_message_text") and (
                "problem with the server" in f"{e.text} {e.desc}".lower() or "[400]" in f"{e.text} {e.desc}"
            ):
                return True
        return False

    def _search_results(self, query: str) -> list[Element]:
        """Recover a submitted search that left the edit field and suggestions open."""
        expected = strip_bidi(query).casefold()
        attempt = loading = 0
        while attempt < 4:
            raw = self.screen.elements()
            self.driver.check_environment(raw)
            if getattr(self.driver, "recovered_focus", False):
                raw = self.screen.elements()
            elements = filter_app_elements(raw)
            editing = any(e.resource_id.endswith(":id/search_edit_text") for e in elements)
            if not editing:
                if any(e.resource_id.endswith((":id/search_query", ":id/chip_bar_container"))
                       or any(e.says(label) for label in ("filters", "All", "Videos", "Channels", "More options"))
                       for e in elements):
                    return elements
                loading += 1          # submitted: the page still loads, which takes long on a slow line
                if loading > SLOW_LOAD_READS:
                    break
                self.driver.pause(0.8)
                continue
            if attempt == 3:
                break
            suggestion = next((
                e for e in elements if e.enabled and e.area > 0 and e.resource_id.endswith(":id/text")
                and strip_bidi(e.text).casefold() == expected
            ), None)
            if attempt != 1 and suggestion is not None and self.driver.safe_tap(suggestion):
                self.driver.pause(2.0)
            elif attempt == 2 and keyboard_visible(self.phone, raw):
                self.screen.press_back()
                self.driver.pause(0.8)
            else:
                # Use the key event here because the original IME coordinate tap can miss.
                self.phone.shell("input keyevent 66", timeout=15)
                self.driver.pause(1.5)
            attempt += 1
        return []

    @staticmethod
    def _clickable_enclosing(els: list[Element], target: Element) -> Element:
        if target.clickable:
            return target
        tx, ty = target.center
        candidates = [
            e for e in els
            if e.enabled and e.clickable and e.area > 0
            and (e.bounds[3] - e.bounds[1]) <= 300
            and e.bounds[0] <= tx <= e.bounds[2]
            and e.bounds[1] <= ty <= e.bounds[3]
        ]
        return min(candidates, key=lambda e: e.area) if candidates else target

    def _filter_menu_row(self, els: list[Element]) -> Element | None:
        """The "Search filters" row of the More options menu.

        The chip bar below the search field is also named "filters". Its centre is on the menu's "Help & feedback"
        row, so a tap there opened Help and ended the seed search (2026-12-27). Skip that full-width bar.
        """
        row = next((e for e in els if e.enabled and e.says("Search filters")), None)
        if row is not None:
            return row
        width = self.screen.size()[0]
        return next((e for e in els if e.enabled and e.says("Filters")
                     and not e.resource_id.endswith(":id/chip_bar_container")
                     and e.bounds[2] - e.bounds[0] < width * 0.8), None)

    def _open_channel_filter(
        self,
        res_els: list[Element],
        height: int,
        *,
        label: str = "Channels",
        deadline: float | None = None,
    ) -> bool:
        """Apply a YouTube result filter via a chip, the filter sheet, or OCR."""

        def _deadline_hit() -> bool:
            return deadline is not None and self._seed_watch_left(deadline) <= 0.0

        def _is_gms_help(els: list[Element]) -> bool:
            return any((e.resource_id or "").startswith("com.google.android.gms:id/gh_") for e in els)

        def _read_filter_els() -> list[Element]:
            return self._read_checked_elements()

        def _back_out_gms_help() -> list[Element]:
            # Accidental tap into Help & feedback: wait for Help transition to settle, press Back, re-check.
            if _deadline_hit():
                return []
            self.driver.sleep(1.2)
            out: list[Element] = []
            for _ in range(2):
                if _deadline_hit():
                    return []
                self.screen.press_back()
                self.driver.sleep(1.0)
                out = _read_filter_els()
                if not _is_gms_help(out):
                    break
            return out

        if _deadline_hit():
            return False

        ch_chip = next((e for e in res_els if e.enabled and e.bounds[1] < height * 0.35 and e.says(label)), None)
        if ch_chip is not None and self.driver.safe_tap(ch_chip):
            self.driver.sleep(2.0)
            return True

        bar = (
            next(
                (e for e in res_els if e.resource_id.endswith(":id/chip_bar_container") and e.area > 0 and e.center[1] < height * 0.35),
                None,
            )
            or next((e for e in res_els if e.says("filters") and e.area > 0 and e.center[1] < height * 0.35), None)
            or next(
                (e for e in res_els if e.resource_id.endswith(":id/chip_cloud_chip_modern_text") and e.area > 0 and e.center[1] < height * 0.35),
                None,
            )
        )
        if bar is not None:
            width = self.screen.size()[0]
            y = bar.center[1]
            for _ in range(4):
                if _deadline_hit():
                    return False
                plan = self.driver.human.curve_swipe(
                    (width * 0.85, y), (width * 0.15, y), width=width, height=height, duration_s=0.4,
                )
                if hasattr(self.screen, "swipe_curve"):
                    self.screen.swipe_curve(plan)
                else:
                    self.phone.swipe(int(width * 0.85), y, int(width * 0.15), y, 400)
                self.driver.sleep(0.8)
                res_els = _read_filter_els()
                if _deadline_hit():
                    return False
                ch_chip = next((e for e in res_els if e.enabled and e.area > 0
                                and e.bounds[1] < height * 0.35 and e.says(label)), None)
                if ch_chip is not None and self.driver.safe_tap(ch_chip):
                    self.driver.sleep(2.0)
                    return True

        if _deadline_hit():
            return False
        more_btn = next((e for e in res_els if e.enabled and e.bounds[1] < height * 0.25 and e.says("More options")), None)
        if more_btn is not None:
            menu_els: list[Element] = []
            menu_opened = False
            cur_res = res_els
            for _more_try in range(3):
                if _deadline_hit():
                    return False
                if not self.driver.safe_tap(self._clickable_enclosing(cur_res, more_btn)):
                    break
                self.driver.sleep(1.0)
                menu_els = _read_filter_els()
                if _deadline_hit():
                    return False
                if _is_gms_help(menu_els):
                    cur_res = _back_out_gms_help()
                    if _deadline_hit():
                        return False
                    more_btn = next(
                        (e for e in cur_res if e.enabled and e.bounds[1] < height * 0.25 and e.says("More options")),
                        None,
                    )
                    if more_btn is None:
                        break
                    continue
                for _ in range(2):                     # the menu fades in: read again before the next tap
                    if self._filter_menu_row(menu_els) is not None or not any(
                        e.resource_id.endswith(":id/search_query") for e in menu_els
                    ):
                        break
                    self.driver.sleep(0.6)
                    menu_els = _read_filter_els()
                    if _deadline_hit():
                        return False
                if self._filter_menu_row(menu_els) is not None:
                    menu_opened = True
                    break
                if any(e.resource_id.endswith(":id/search_query") for e in menu_els):
                    cur_res = menu_els
                    more_btn = next(
                        (e for e in cur_res if e.enabled and e.bounds[1] < height * 0.25 and e.says("More options")),
                        None,
                    )
                    if more_btn is None:
                        break
                    continue
                menu_opened = True
                break
            if not menu_opened or _deadline_hit():
                return False

            def _in_filter_dialog(cur: list[Element]) -> bool:
                return any(
                    e.resource_id.endswith(":id/filter_dialog_content")
                    or e.says("Apply")
                    or e.says("Type")
                    or e.says("All")
                    or e.says(label)
                    or e.says(label.removesuffix("s"))
                    for e in cur
                )

            sheet_els: list[Element] = []
            for attempt in range(2):
                if _deadline_hit():
                    return False
                filters_btn = self._filter_menu_row(menu_els)
                if filters_btn is None or not self.driver.safe_tap(self._clickable_enclosing(menu_els, filters_btn)):
                    if attempt == 0 and not any(e.resource_id.endswith(":id/search_query") or e.says("filters") for e in menu_els):
                        self.screen.press_back()
                        self.driver.sleep(0.8)
                    return False
                self.driver.sleep(1.0)
                sheet_els = _read_filter_els()
                if _deadline_hit():
                    return False
                if _is_gms_help(sheet_els):
                    _back_out_gms_help()
                    return False
                if _in_filter_dialog(sheet_els):
                    break
                if self._filter_menu_row(sheet_els) is not None:
                    menu_els = sheet_els
                    continue
                break
            if _deadline_hit():
                return False
            channel_opt = next((e for e in sheet_els if e.enabled and (e.says(label.removesuffix("s")) or e.says(label))), None)
            for _open_try in range(2):
                if _deadline_hit():
                    return False
                if channel_opt is None:
                    type_btn = (
                        next((e for e in sheet_els if e.enabled and e.clickable and e.says("All")), None)
                        or next((e for e in sheet_els if e.enabled and e.says("All")), None)
                        or next((e for e in sheet_els if e.enabled and e.clickable and e.says("Type")), None)
                        or next((e for e in sheet_els if e.enabled and e.says("Type")), None)
                    )
                    if type_btn is not None and self.driver.safe_tap(type_btn):
                        self.driver.sleep(0.8)
                        sheet_els = _read_filter_els()
                        if _deadline_hit():
                            return False
                        channel_opt = next((e for e in sheet_els if e.enabled and (e.says(label.removesuffix("s")) or e.says(label))), None)
                apply_els: list[Element] = []
                apply_btn: Element | None = None
                if channel_opt is not None:
                    for _pick_try in range(3):
                        if _deadline_hit():
                            return False
                        if not self.driver.safe_tap(channel_opt):
                            break
                        self.driver.sleep(0.8)
                        apply_els = _read_filter_els()
                        if _deadline_hit():
                            return False
                        apply_btn = next((e for e in apply_els if e.enabled and e.says("Apply")), None)
                        if apply_btn is not None:
                            break
                        # Android Spinner PopupWindow can stay open after one tap; re-locate and retry.
                        still_opt = next(
                            (e for e in apply_els if e.enabled and (e.says(label.removesuffix("s")) or e.says(label))),
                            None,
                        )
                        if still_opt is None:
                            break
                        channel_opt = still_opt
                if apply_btn is not None:
                    if _deadline_hit():
                        return False
                    type_selected = any(
                        e.enabled and (e.says(label.removesuffix("s")) or e.says(label))
                        for e in apply_els
                    )
                    if not type_selected and _open_try == 0 and any(e.enabled and e.says("All") for e in apply_els):
                        sheet_els = apply_els
                        channel_opt = None
                        continue
                    if self.driver.safe_tap(apply_btn):
                        self.driver.sleep(2.0)
                        after_apply = _read_filter_els()
                        if _deadline_hit():
                            return True
                        if any(e.resource_id.endswith(":id/filter_dialog_content") or e.says("Apply") for e in after_apply):
                            apply_retry = next((e for e in after_apply if e.enabled and e.says("Apply")), None)
                            if apply_retry is not None and self.driver.safe_tap(apply_retry):
                                self.driver.sleep(2.0)
                                _read_filter_els()
                        return True
                break
            for _ in range(2):
                if _deadline_hit():
                    return False
                cur = _read_filter_els()
                if _deadline_hit():
                    return False
                if any(
                    e.resource_id.endswith(":id/search_query")
                    or (e.bounds[1] < height * 0.25 and e.says("More options"))
                    for e in cur
                ):
                    break
                self.screen.press_back()
                self.driver.sleep(0.8)
            return False

        if _deadline_hit():
            return False
        ch_chip, _, _ = self._with_optional_ocr(
            lambda f_els: next((e for e in f_els if e.enabled and e.bounds[1] < height * 0.35 and e.says(label)), None),
        )
        if ch_chip is not None and self.driver.safe_tap(ch_chip):
            self.driver.sleep(2.0)
            return True
        return False

    @staticmethod
    def _verified_title_variants(verified_title: str) -> set[str]:
        """Return exact verified channel title plus safe branch-suffix drop (e.g. 'Ch. hololive-EN' -> 'Ch. hololive')."""
        vt = strip_bidi(verified_title or "").strip().casefold()
        if not vt:
            return set()
        variants = {vt}
        stripped = re.sub(r"-(?:en|id|jp)$", "", vt).strip()
        if stripped != vt and len(stripped) >= 8 and len(stripped.split()) >= 2:
            variants.add(stripped)
        return variants

    @staticmethod
    def _matches_verified_channel_name(raw: str, verified_title: str) -> bool:
        """Match an exact verified channel title or title + Verified/subscriber metadata (rejecting lookalikes)."""
        variants = YouTubeWarmup._verified_title_variants(verified_title)
        if not variants:
            return False
        low = strip_bidi(raw or "").strip().casefold().removeprefix("go to channel ").strip()
        if not low:
            return False
        for vt in variants:
            if low == vt:
                return True
            if re.match(
                rf"^{re.escape(vt)}(?:,\s*verified\b|\s*[-•·,]\s*(?:\d|verified\b|@))",
                low,
                re.I,
            ):
                return True
        return False

    @staticmethod
    def _match_hidden_handle_channel(els: list[Element], target: SeedTarget, height: int) -> str | None:
        """Match a verified channel's display title when YouTube's Litho header omits `@handle`."""
        if not target.handle or not target.verified_title:
            return None
        has_channel_tab = any(
            height * 0.08 <= e.bounds[1] <= height * 0.75
            and any(e.says(label) for label in ("Videos", "Shorts", "Home"))
            for e in els
        )
        has_header = any(
            80 <= e.bounds[1] < height * 0.62
            and any(YouTubeWarmup._matches_verified_channel_name(label, target.verified_title) for label in (e.text, e.desc))
            for e in els
        )
        return target.handle if has_channel_tab and has_header else None

    def _wait_shorts_ready(self, els: list[Element]) -> list[Element]:
        """Wait for the Shorts loading spinner. Never swipe on while a video still loads: on a slow line that is a row of
        unseen videos (2026-12-24)."""
        if self.spec.test_mode:
            return els
        for _ in range(SLOW_LOAD_READS):
            if not any(
                e.resource_id.endswith(":id/reel_playback_loading_spinner") or e.says("Please Wait")
                for e in els
            ):
                return els
            self.driver.sleep(1.5)
            els = self._read_checked_elements()
        raise SessionCutoff("feed_stuck", "the internet is too slow: a Short did not load")

    @staticmethod
    def _seed_playing(elements: list[Element], *, shorts: bool) -> bool:
        """Require a playback control that shows the opened video is playing."""
        if any(e.resource_id.endswith((":id/search_query", ":id/search_edit_text")) for e in elements):
            return False
        return is_real_video_player("youtube", elements, long_form=not shorts)

    def _resolve_shorts_frame(self, elements: list[Element]) -> tuple[list[Element] | None, bool]:
        """Return ``(playing_elements, is_ad)`` with at most one OCR read for blank Litho Shorts."""
        has_shorts_surface = any(
            e.resource_id.endswith((":id/reel_watch_fragment_root", ":id/reel_player_page_container"))
            for e in elements
        ) and not any(
            e.resource_id.endswith((":id/search_query", ":id/search_edit_text"))
            for e in elements
        )
        if self._seed_playing(elements, shorts=True):
            return elements, False
        if has_shorts_surface and any(
            _LITHO_AD_RE.search(strip_bidi(v))
            for e in elements
            for v in (e.text, e.desc)
            if v
        ):
            return None, True
        if not is_youtube_blank_litho_shorts_container(elements):
            return None, False
        try:
            ocr_els = filter_app_elements(self.screen.elements(force_ocr=True))
        except Exception as exc:  # noqa: BLE001 - OCR may be unavailable
            if _is_youtube_fatal_stop(exc):
                raise
            return None, False
        if self._seed_playing(ocr_els, shorts=True):
            return ocr_els, False
        is_ad = has_shorts_surface and any(
            _LITHO_AD_RE.search(strip_bidi(v))
            for e in ocr_els
            for v in (e.text, e.desc)
            if v
        )
        return None, is_ad

    def _ensure_shorts_playing(self, elements: list[Element]) -> list[Element] | None:
        """Return playing elements, running one fail-closed OCR read for a blank Litho Shorts frame."""
        playing, _ = self._resolve_shorts_frame(elements)
        return playing

    def _extract_shorts_meta(self, els: list[Element]) -> tuple[str, str]:
        width, height = self.screen.size()
        creator = ""
        creator_y2: int | None = None
        fallback_creator = ""
        fallback_y2: int | None = None
        display_name = ""
        title_candidates: list[tuple[Element, str]] = []
        # Pre-pass: prefer @handle in the bottom Shorts channel strip (y >= 0.60h) so
        # upper/in-video watermarks cannot hijack the channel handle before title filtering.
        for e in els:
            if e.resource_id.endswith(":id/reel_playback_loading_spinner"):
                continue
            t = _EMAIL_RE.sub("", strip_bidi(e.text or "")).strip()
            d = _EMAIL_RE.sub("", strip_bidi(e.desc or "")).strip()
            if height * 0.08 <= e.bounds[1] and e.bounds[3] <= height * 0.90:
                for raw_val in (t, d):
                    m = _YT_SHORTS_HANDLE_RE.search(raw_val)
                    if m:
                        handle_tok = m.group(1).rstrip(".,;:!?…·")
                        if (
                            len(handle_tok) >= 4
                            and any(ch.isalnum() for ch in handle_tok[1:])
                            and not _YT_CTA_WATERMARK_RE.search(raw_val)
                        ):
                            if not creator and e.bounds[0] < width * 0.85 and e.bounds[1] >= height * 0.60:
                                creator = handle_tok
                                creator_y2 = e.bounds[3]
                            elif (
                                not fallback_creator
                                and (
                                    e.resource_id != "vision:ocr"
                                    or (e.bounds[0] < width * 0.78 and e.bounds[1] >= height * 0.55)
                                )
                            ):
                                fallback_creator = handle_tok
                                fallback_y2 = e.bounds[3]
                            break
                    if not display_name:
                        for prefix in ("go to channel ", "subscribe to "):
                            if raw_val.casefold().startswith(prefix):
                                display_name = raw_val[len(prefix):].rstrip(".").strip()
                                break
        if not creator:
            creator = fallback_creator
            creator_y2 = fallback_y2
        for e in els:
            if e.resource_id.endswith(":id/reel_playback_loading_spinner"):
                continue
            t = _EMAIL_RE.sub("", strip_bidi(e.text or "")).strip()
            d = _EMAIL_RE.sub("", strip_bidi(e.desc or "")).strip()
            val = t or d
            if creator and val.startswith(creator):
                val = val[len(creator):].strip(" -|·")
            low = val.lower()
            if (
                val
                and val != creator
                and low not in YouTubeWarmup._SHORTS_META_IGNORE
                and not low.startswith(("go to channel ", "subscribe to "))
                and not _YT_CTA_WATERMARK_RE.search(val)
                and not re.fullmatch(r"@\S{1,2}", val)
                and not re.match(r"^search\s*[\"']", low)
                and not re.match(r"^\d+\s+minutes?\s+\d+\s+seconds?\s+of\s+\d+\s+minutes?", low)
                and not val.endswith(", ,")
                and e.bounds[0] < width * 0.78
                and height * 0.55 <= e.bounds[1] <= height * 0.92
                and not any(v == val for _, v in title_candidates)
            ):
                title_candidates.append((e, val))
        non_ocr = [(e, v) for e, v in title_candidates if e.resource_id != "vision:ocr"]
        if non_ocr:
            return creator or display_name, " ".join(v for _, v in non_ocr).strip()
        ocr_candidates = [(e, v) for e, v in title_candidates if e.resource_id == "vision:ocr"]
        if not ocr_candidates:
            return creator or display_name, ""
        if creator_y2 is not None:
            below = [(e, v) for e, v in ocr_candidates if e.bounds[1] >= creator_y2 - 4]
            if below:
                ocr_candidates = below
            caption_boxes = [
                e for e in els
                if not e.resource_id
                and e.clickable
                and not (e.text or "").strip()
                and not (e.desc or "").strip()
                and 0 < e.bounds[0] <= width * 0.12
                and width * 0.65 <= e.bounds[2] <= width * 0.90
                and creator_y2 - 12 <= e.bounds[1] <= height * 0.92
                and 30 <= (e.bounds[3] - e.bounds[1]) <= 240
            ]
            if caption_boxes:
                box = min(caption_boxes, key=lambda b: b.bounds[1])
                boxed = [
                    (e, v) for e, v in ocr_candidates
                    if box.bounds[1] - 12 <= (e.bounds[1] + e.bounds[3]) / 2 <= box.bounds[3] + 12
                ]
                if boxed:
                    ocr_candidates = boxed
        # Group same-row OCR fragments (within 18px vertically) and order left-to-right within each row
        # so 1px vertical jitter cannot swap halves of the same caption line.
        ocr_candidates.sort(key=lambda item: (item[0].bounds[1], item[0].bounds[0]))
        rows: list[list[tuple[Element, str]]] = []
        for item in ocr_candidates:
            e = item[0]
            if rows and abs(e.bounds[1] - rows[-1][0][0].bounds[1]) <= 18:
                rows[-1].append(item)
            else:
                rows.append([item])
        wrap_gap = max(24, int(height * 0.015))
        kept: list[str] = []
        prev_y2: int | None = None
        for row in rows:
            row.sort(key=lambda item: item[0].bounds[0])
            row_y1 = min(e.bounds[1] for e, _ in row)
            row_y2 = max(e.bounds[3] for e, _ in row)
            if prev_y2 is not None and row_y1 - prev_y2 > wrap_gap:
                break
            prev_y2 = row_y2
            for _, v in row:
                cleaned = " ".join(re.sub(r"[\s.…]+$", "", v).split())
                if cleaned:
                    kept.append(cleaned)
        return creator or display_name, _canonicalize_ocr_shorts_caption(" ".join(kept))

    def _extract_shorts_meta_with_ocr(self, els: list[Element]) -> tuple[str, str]:
        """Extract Shorts creator/caption with safe OCR fallback when player accessibility metadata is blank."""
        self._last_shorts_ocr_els = None
        creator, caption = self._extract_shorts_meta(els)
        if creator and caption:
            return creator, caption
        if not (
            self._seed_playing(els, shorts=True)
            or is_youtube_blank_litho_shorts_container(els)
        ):
            return creator, caption
        try:
            ocr_els = filter_app_elements(self.screen.elements(force_ocr=True))
        except Exception as exc:  # noqa: BLE001 - OCR may be unavailable
            if _is_youtube_fatal_stop(exc):
                raise
            return creator, caption
        if any(
            e.resource_id.endswith((":id/search_query", ":id/search_edit_text"))
            or any(
                strip_bidi(v).casefold().startswith(("sponsored", "skip ad", "paid partnership"))
                for v in (e.text, e.desc)
                if v
            )
            for e in ocr_els
        ):
            return creator, caption
        if not self._seed_playing(ocr_els, shorts=True):
            return creator, caption
        self._last_shorts_ocr_els = ocr_els
        ocr_creator, ocr_caption = self._extract_shorts_meta(ocr_els)
        return creator or ocr_creator, caption or ocr_caption

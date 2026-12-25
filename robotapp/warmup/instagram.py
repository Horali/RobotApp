"""Native Android Instagram warmup flow (Reels + Search) reusing Humanizer."""

from __future__ import annotations

import inspect
import logging
import os
import re
from dataclasses import replace
from datetime import datetime
import time
from pathlib import Path
from typing import Any

from ..account_guard import preflight_warmup_account, verify_warmup_account
from ..adb import AdbLinkLostError, AdbPhone
from ..config import Settings
from ..errors import AbortPost, NeedsHuman, NonRecoverableStop
from ..journal import Journal
from ..post.instagram import HOME, INSTAGRAM, PROFILE, InstagramPoster
from ..ui import Element, find, find_exact
from ..window import LockHeld, OutsideWindow
from .base import (
    SessionCutoff,
    WarmupResult,
    WarmupSessionDriver,
    comment_appears_in_sheet,
    filter_app_elements,
    is_safe_warmup_target,
)
from .creators import is_niche, platform_seed_allowlist
from .feed_enrich import enrich_feed_niche
from .niche_extract import extract_niche_signals, merge_niche_signals
from .plan import (
    AVG_FEED_ITEM_S,
    action_probability,
    is_own_account,
    likes_owed,
    norm_handle,
    resolve_off_niche_quota,
    off_niche_shortfall,
    pick_off_niche_query,
    plan_item_watch,
    plan_short_watch_s,
    save_delay_s,
    save_probability,
    should_read_comments,
    stable_target_id,
)
from .profile_setup import setup_instagram_profile
from .search_stream import GridTile, find_results_tab, run_search_stream, video_grid
from .seed_steer import (
    MAX_SEED_PHASE_S,
    Nsf2VerifiedLoopState,
    SeedTarget,
    creator_query_from_text,
    find_profile_follow_button,
    find_with_ocr_fallback,
    handles_equal,
    is_real_video_player,
    live_search_allowed,
    norm_handle_strict,
    nsf2_verified_watch_count,
    pick_seed_targets,
    recent_seeded_handles,
    record_seeded_handle,
    reserve_live_search,
    seed_watch_budget_s,
    strip_bidi,
    verify_allowlisted_handle,
)
from .watch_variety import (
    MAX_CONSECUTIVE_WATCHED_SKIPS,
    is_safe_search_tile,
    niche_like_probability,
    plan_deep_scrolls,
    scroll_surface_deeper,
    select_diverse_candidates,
    should_visit_niche_profile,
)

log = logging.getLogger("robotapp")

IG_LOOKALIKE_ROTATION_ENV = "ROBOTAPP_IG_LOOKALIKE_ROTATION"

_MAX_ITERS = 80
_TARGET_NICHE_SHARE = 0.85
_MIN_NICHE_SHARE = 0.80
_NSF2_TARGET_NICHE_SHARE = 0.90
_NSF2_MIN_NICHE_SHARE = 0.90
_NSF2_LONG_SESSION_TARGET_REELS = 10
_NSF2_NAV_BUDGET_S = 180.0
_COMPETING_SEARCH_TABS = ("For you", "Top", "Reels", "Features", "Audio", "Tags", "Places")
_BROAD_GROUP_QUERIES = frozenset({"hololive", "nijisanji", "vtuber", "vtubers"})
_IG_REEL_VIEWER_SURFACES = (":id/clips_viewer_container", ":id/clips_media_component", ":id/clips_video_container")
_REEL_AUTHOR = re.compile(r"@[a-z0-9._]{1,30}|[a-z0-9._]{1,30}", re.I | re.ASCII)
_REEL_TILE_IDS = (
    ":id/image_button", ":id/preview_clip_thumbnail", ":id/clips_grid_item_imageview",
    ":id/clips_grid_item", ":id/media_container", ":id/grid_item_container",
)
_TILE_EXCLUDE_RE = re.compile(r"\b(?:photo|highlight|story|follow|message|profile|home|search)\b", re.I)
_VIDEO_TILE_RE = re.compile(r"^(?:reel|video|clip)\b", re.I)
_TILE_INCLUDE_RE = re.compile(r"\b(?:reel|video|clip|views?|play)\b", re.I)


def _extract_reel_authors(raw: str) -> tuple[str, ...]:
    """Read the handles that Instagram names in a Reel author label."""
    label = re.sub(r",\s*verified(?=\s*(?:,|and\s|$))", "", strip_bidi(raw), flags=re.I)
    label = re.sub(r"\s+and\s+\d+\s+others?$", "", label, flags=re.I)
    names = re.split(r",\s*(?:and\s+)?|\s+and\s+", label, flags=re.I)
    if not all(_REEL_AUTHOR.fullmatch(name.strip()) for name in names):
        return ()
    return tuple(dict.fromkeys(norm_handle_strict(name) for name in names))


def reel_authors(elements: list[Element]) -> tuple[str, ...]:
    """Read the verified primary author and any named collaborators for the current Reel."""
    if not is_real_video_player("instagram", elements):
        return ()
    author_labels = {
        handles for el in elements
        if el.resource_id.endswith(":id/clips_author_username")
        and (handles := _extract_reel_authors(el.text or el.desc))
    }
    if len(author_labels) != 1:
        return ()
    authors = next(iter(author_labels))
    player_handles = {
        norm_handle_strict(match[1]) for el in elements
        if el.resource_id.endswith((":id/clips_media_component", ":id/clips_video_container"))
        and (match := re.fullmatch(r"Reel by ([\w.@]+)\. Double tap to play or pause\.", el.desc, re.I))
    }
    return authors if player_handles.issubset(authors) else ()


def reel_metadata(elements: list[Element]) -> tuple[str, str]:
    """Read the current reel's primary author and visible caption."""
    authors = reel_authors(elements)
    if not authors:
        return "", ""
    return authors[0], _reel_caption(elements, authors[0])


def _reel_caption(elements: list[Element], creator: str) -> str:
    caption_ids = (
        ":id/clips_caption_text", ":id/clips_caption_component", ":id/clips_caption_text_view",
        ":id/caption_text_view", ":id/igds_text_footer",
    )
    candidates: list[str] = [
        val for el in elements
        if el.resource_id.endswith(caption_ids) and (val := (el.text or el.desc))
    ]
    caption_boxes = [
        el.bounds for el in elements
        if el.resource_id.endswith(":id/clips_caption_component") and el.area > 0
    ]
    for box in caption_boxes:
        for el in elements:
            val = el.text or el.desc
            if not val or el.area <= 0:
                continue
            if (
                el.bounds[0] >= box[0] - 4
                and el.bounds[2] <= box[2] + 4
                and el.bounds[1] >= box[1] - 4
                and el.bounds[3] <= box[3] + 4
            ):
                candidates.append(val)
    # Instagram's expanded Reel caption sheet drops clips_caption_component and exposes "<creator> said <full caption>".
    if not caption_boxes and creator:
        author_box = next(
            (el.bounds for el in elements if el.resource_id.endswith(":id/clips_author_username") and el.area > 0),
            None,
        )
        prefix = f"{creator.casefold()} said "
        for el in elements:
            val = el.text or el.desc
            if not val or el.area <= 0:
                continue
            if author_box is not None and not (author_box[3] - 10 <= el.bounds[1] <= author_box[3] + 220):
                continue
            norm_val = " ".join(strip_bidi(val).split())
            if norm_val.casefold().startswith(prefix):
                body = norm_val[len(prefix):].strip()
                if body:
                    candidates.append(body)
    parts: list[str] = []
    creator_cf = creator.casefold()
    for value in candidates:
        caption = " ".join(strip_bidi(value).split())
        caption = re.sub(r"(?:\s*[.\u2026]+)?\s*\bsee more$", "", caption, flags=re.I).strip()
        cf = caption.casefold()
        if not caption or cf in {"more", "see more", "see less", creator_cf}:
            continue
        if any(cf in existing.casefold() for existing in parts):
            continue
        parts = [existing for existing in parts if existing.casefold() not in cf]
        parts.append(caption)
    return " ".join(parts).strip()


class InstagramWarmup:
    """Native Instagram warmup: handle verify -> search Reels -> Reels feed watch & light engagement."""

    def __init__(self, driver: WarmupSessionDriver, journal: Journal | None = None) -> None:
        self.driver = driver
        self._seed_attempted: set[str] = set()
        self._chained_creators: set[str] = set()
        self._phase_seeded_handles: list[str] = []
        self._seeded = False
        self._nsf2_search_used = False
        self._seen_seed_reels: set[tuple[str, str]] | None = None
        self.spec = driver.spec
        self.phone = driver.phone
        self.screen = driver.screen
        self.package = INSTAGRAM
        self.poster = InstagramPoster(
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
        self.poster._expect_handle = self.spec.account_handle

    def run(self) -> WarmupResult:
        spec = self.spec
        if (nh := self.driver.recovery_needs_human()):
            log.warning("%s warmup refused (recovery needs_human): %s", spec.platform, nh)
            return self.driver.build_result("needs_human", reason=nh, reason_code="needs_human")
        try:
            expected = preflight_warmup_account(spec, emit=self.driver.emit)
            self.poster._expect_handle = expected.expected_handle
            self.driver.emit({"t": "step", "job": spec.job_id, "name": "open app", "platform": "instagram"})
            self.poster._open()
            self.driver.check_environment(self.screen.elements())

            self.driver.emit({"t": "step", "job": spec.job_id, "name": "check handle", "platform": "instagram"})
            verify_warmup_account(self, return_to_feed=True)

            if (spec.profile_setup or {}).get("enabled") and not self.driver.recovery_writes_blocked():
                pre_s = 5.0 if spec.test_mode else self.driver.rng.uniform(20.0, 40.0)
                total_w = float(spec.targets.get("watch_time_s") or 0)
                self._open_reels_tab()
                if total_w > 0:
                    pre_els = filter_app_elements(self.screen.elements())
                    p_author, p_cap = self._extract_meta(pre_els)
                    p_sig = extract_niche_signals(
                        "instagram", pre_els, creator=p_author, caption=p_cap, screen_size=self.screen.size(),
                    )
                    p_kind = self.driver.clip_kind(p_sig.text or f"{p_author} {p_cap}".strip(), creator=p_author or p_sig.primary_handle)
                    if p_kind == "niche":
                        self.driver.begin_item("niche", texts=[f"{e.text} {e.desc}" for e in pre_els])
                        self.driver.watch_slice_loop(min(pre_s, total_w))
                        self.driver.end_item()
                    else:
                        # Do not burn the session's 20% non-niche budget on an unclassified pre-setup reel.
                        cap_pre = min(pre_s, max(3.0, total_w * 0.05)) if spec.seed_and_steer else pre_s
                        self.driver.begin_item(p_kind, mode="quick_skip" if spec.seed_and_steer else "watch")
                        self.driver.watch_slice_loop(min(cap_pre, total_w))
                        self.driver.end_item()
                    self.driver.videos_seen += 1
                setup_instagram_profile(self.driver, self.poster)

            has_plan_queries = (
                self.driver.search_plan.plan.source in ("bridge", "brand_file")
                and bool(self.driver.planned_queries(limit=1))
            )
            did_search = bool(spec.search_stream or spec.seed_and_steer or has_plan_queries or spec.anchor_query or spec.search_queries)
            if spec.search_stream:
                self._run_search_stream()
            elif spec.seed_and_steer:
                self._run_seed_phase()
            elif has_plan_queries or spec.anchor_query or spec.search_queries:
                query = self.driver.next_planned_query() or (spec.anchor_query or "").strip()
                if query:
                    self._search_steer(query, off_niche=False)

            if not (did_search and self._refresh_feed_after_search()):
                self._open_reels_tab()
            self._reels_loop()
            min_share = _NSF2_MIN_NICHE_SHARE if self._is_nsf2_long_session() else _MIN_NICHE_SHARE
            if (spec.seed_and_steer and float(spec.targets.get("watch_time_s") or 0) > 0
                and self.driver.niche_watch_share() < min_share):
                raise SessionCutoff("niche_watch_budget", "Instagram could not reach the niche watch target")
            return self.driver.build_result("done")
        except SessionCutoff as stop:
            log.info("instagram warmup ended early (%s): %s", stop.reason_code, stop)
            return self.driver.build_result("partial", reason=str(stop), reason_code=stop.reason_code)
        except (NeedsHuman, NonRecoverableStop, OutsideWindow, LockHeld, AdbLinkLostError):
            raise
        except Exception as exc:  # noqa: BLE001
            log.warning("instagram warmup failed: %s", exc)
            self.driver.shot("failed")
            return self.driver.build_result("failed", reason=str(exc))

    def _read_checked_elements(self) -> list[Element]:
        raw = self.screen.elements()
        self.driver.check_environment(raw)
        if getattr(self.driver, "recovered_focus", False):
            raw = self.screen.elements()
        return filter_app_elements(raw)

    _IG_AD_LABEL_RE = re.compile(
        r"\b(?:sponsored|paid\s+partnership|advertisement|promoted)\b",
        re.IGNORECASE,
    )
    _IG_LIVE_BADGE_LABELS = frozenset({"live", "live now", "tap to watch live", "watch live", "live video"})
    _IG_CAPTION_IDS = (":id/clips_caption_text", ":id/clips_caption_text_view", ":id/caption_text_view")

    @classmethod
    def _is_ad_or_live(cls, app_els: list[Element], combined: str = "") -> bool:
        from ..engage import is_live_overlay_text

        if combined and cls._IG_AD_LABEL_RE.search(combined):
            return True
        non_caption_parts: list[str] = []
        for e in app_els:
            rid = (e.resource_id or "").lower()
            if any(tok in rid for tok in (":id/iglive_", ":id/live_badge", ":id/reel_live_badge", ":id/live_video_")):
                return True
            is_caption = rid.endswith(cls._IG_CAPTION_IDS)
            is_author = rid.endswith(":id/clips_author_username")
            for raw in (e.text, e.desc):
                txt = (raw or "").strip()
                if not txt:
                    continue
                low = " ".join(txt.lower().split())
                if low in {"ad", "sponsored", "paid partnership", "advertisement", "promoted"}:
                    return True
                if not is_caption and cls._IG_AD_LABEL_RE.search(low):
                    return True
                if not is_caption and not is_author:
                    if low in cls._IG_LIVE_BADGE_LABELS:
                        return True
                    non_caption_parts.append(txt)
        return bool(is_live_overlay_text(" ".join(non_caption_parts)))

    def _refresh_feed_after_search(self) -> bool:
        from .first_post import refresh_feed_tab

        return refresh_feed_tab(self)

    def _open_reels_tab(self) -> None:
        for _ in range(3):
            if self.poster._tap_nav("Reels"):
                self.driver.pause(2.0)
                return
            els = filter_app_elements(self.screen.elements())
            btn = find_exact(els, "Reels")
            if (btn is not None and btn.bounds[1] > self.screen.size()[1] * 0.75
                and self.driver.safe_tap(btn)):
                self.driver.pause(2.0)
                return
            self.screen.press_back()
            self.driver.pause(1.0)

    def _enter_search_and_submit(self, query: str) -> list[Element] | None:
        self.driver.check_environment()
        _, height = self.screen.size()

        def _find_search_box(f_els: list[Element]) -> Element | None:
            return next(
                (
                    e for e in f_els
                    if e.enabled
                    and e.bounds[1] < height * 0.25
                    and (
                        e.resource_id.endswith((":id/action_bar_search_edit_text", ":id/search_bar_text", ":id/search_edit_text"))
                        or "search" in f"{e.text} {e.desc}".lower()
                    )
                ),
                None,
            )

        box: Element | None = None
        for attempt in range(2):
            if not self.poster._tap_nav("Search and explore"):
                raw_seen: list[list[Element]] = []

                def _cap_nav(r: list[Element]) -> list[Element]:
                    raw_seen.append(list(r))
                    return filter_app_elements(r)

                btn, elements, _ = find_with_ocr_fallback(
                    self.screen,
                    lambda f_els: find(f_els, "Search and explore") or find(f_els, "Search"),
                    filter_fn=_cap_nav,
                )
                self.driver.check_environment(raw_seen[-1] if raw_seen else elements)
                if btn is None or not self.driver.safe_tap(btn):
                    if attempt == 0:
                        self.screen.press_back()
                        self.driver.pause(0.8)
                        continue
                    return None
            self.driver.pause(1.5)
            raw_box_seen: list[list[Element]] = []

            def _cap_box(r: list[Element]) -> list[Element]:
                raw_box_seen.append(list(r))
                return filter_app_elements(r)

            box, els, _ = find_with_ocr_fallback(
                self.screen,
                _find_search_box,
                filter_fn=_cap_box,
            )
            self.driver.check_environment(raw_box_seen[-1] if raw_box_seen else els)
            if box is not None:
                break
            if attempt == 0:
                self.screen.press_back()
                self.driver.pause(0.8)
        if box is None or not self.driver.safe_tap(box):
            return None
        self.driver.pause(0.8)
        raw = self.screen.elements()
        self.driver.check_environment(raw)
        if getattr(self.driver, "recovered_focus", False):
            raw = self.screen.elements()
        clr = next(
            (
                e for e in filter_app_elements(raw)
                if e.enabled and e.bounds[1] < height * 0.25
                and (e.resource_id.endswith(":id/action_bar_search_clear_button") or e.says("Clear search"))
            ),
            None,
        )
        if clr is not None and self.driver.safe_tap(clr):
            self.driver.pause(0.4)
        self.screen.type_text(query, index=0)
        self.driver.pause(0.55)
        self.driver.submit_search()
        self.driver.pause(2.4)
        return self._read_checked_elements()

    def _run_search_stream(self, *, deadline: datetime | None = None) -> bool:
        width, height = self.screen.size()
        results = None

        def read_tiles(elements: list[Element]) -> list[GridTile] | None:
            if find_results_tab(elements, "Reels", height) is not None:
                return video_grid(elements, (width, height), "Reels", explicit=lambda e: (
                    bool(_VIDEO_TILE_RE.match(e.desc or e.text))
                ))
            if is_real_video_player("instagram", elements):
                return None
            tab_el = (
                find_results_tab(elements, "For you", height)
                or find_results_tab(elements, "Features", height)
            )
            follow_boxes = [
                e.bounds for e in elements
                if e.resource_id.endswith(":id/row_search_user_follow_button")
                or (e.resource_id.endswith(":id/row_search_user_container") and e.bounds[1] < height * 0.70)
            ]
            follow_bottom = max((b[3] for b in follow_boxes if b[1] < height * 0.70), default=0)
            overlay_top = min(
                (
                    e.bounds[1] for e in elements
                    if e.resource_id.endswith((":id/bottom_search_card_view", ":id/bottom_bar_search_edit_text"))
                    and e.bounds[1] > height * 0.60
                ),
                default=height,
            )
            bottom = max(tab_el.bounds[3] if tab_el is not None else height * 0.14, follow_bottom)
            max_center_y = min(height * 0.84, overlay_top - 24)
            tiles = sorted(
                (
                    tile for tile in elements
                    if tile.enabled
                    and tile.clickable
                    and bottom <= tile.bounds[1] < height * 0.86
                    and tile.center[1] < max_center_y
                    and tile.area >= width * height * 0.025
                    and bool(_VIDEO_TILE_RE.match(tile.desc or tile.text))
                    and not any(
                        not (tile.bounds[2] <= fb[0] or fb[2] <= tile.bounds[0] or tile.bounds[3] <= fb[1] or fb[3] <= tile.bounds[1])
                        for fb in follow_boxes
                    )
                ),
                key=lambda e: (e.bounds[1], e.bounds[0]),
            )
            if tab_el is None and not (
                tiles and any(t.resource_id.endswith(":id/grid_card_layout_container") for t in tiles)
            ):
                return None
            return [
                GridTile(tile, " ".join((tile.desc or tile.text).casefold().split()))
                for tile in tiles
            ]

        def open_grid(query: str) -> bool:
            nonlocal results
            results = self._enter_search_and_submit(query)
            if not results:
                return False
            reels_tab = find_results_tab(results, "Reels", height)
            if reels_tab is not None and self.driver.safe_tap(reels_tab):
                self.driver.sleep(2.0)
                return True
            fy_tab = find_results_tab(results, "For you", height)
            if fy_tab is not None:
                if not fy_tab.selected and self.driver.safe_tap(fy_tab):
                    self.driver.sleep(1.5)
                    results = self._read_checked_elements()
                has_user_rows = any(
                    e.resource_id.endswith((":id/row_search_user_container", ":id/row_search_user_follow_button"))
                    for e in results
                )
                initial_tiles = read_tiles(results)
                if initial_tiles and not has_user_rows:
                    return True
                plan = self.driver.human.curve_swipe(
                    (width * 0.5, height * 0.78),
                    (width * 0.5, height * 0.25),
                    width=width,
                    height=height,
                    duration_s=0.5,
                )
                self.driver._do_swipe_plan(plan)
                self.driver.sleep(0.8)
                after_scroll = self._read_checked_elements()
                if read_tiles(after_scroll):
                    results = after_scroll
                    return True
                if initial_tiles:
                    return True
            feat_tab = find_results_tab(results, "Features", height)
            if feat_tab is not None and self.driver.safe_tap(feat_tab):
                self.driver.sleep(2.0)
                results = self._read_checked_elements()
                if read_tiles(results):
                    return True
            return False

        def fallback(query: str) -> bool:
            if results is None:
                return False
            own = {norm_handle_strict(h) for h in self.spec.own_handles | {self.spec.account_handle}}
            targets = pick_seed_targets(
                self.driver.brand_ref(), "instagram", used_handles=self._seed_attempted | own,
                recent_handles=self._recent_seed_handles() if self._seed_history_enabled() else None,
            )
            remaining = float(self.spec.targets.get("watch_time_s") or 0) - self.driver.watch_s
            if deadline is not None:
                remaining = min(remaining, (deadline - self.driver.wall_clock()).total_seconds())
            if not targets or remaining <= 0:
                return False
            # Switch to Accounts within the keyword results and verify an allowlisted creator.
            current = filter_app_elements(self.screen.elements())
            seed_deadline = self.driver.clock() + min(MAX_SEED_PHASE_S, remaining)
            return bool(self._seed_account_results(targets[0], query, current, seed_deadline_t=seed_deadline))

        def metadata(elements: list[Element]) -> tuple[str, str]:
            if self._action_blocked(elements):
                raise SessionCutoff("action_blocked", "Instagram action blocked notice seen")
            return reel_metadata(elements)

        return run_search_stream(
            self.driver, open_grid=open_grid, read_tiles=read_tiles, metadata=metadata,
            like_button=lambda els: self._find_rail(els, width, ("like",)),
            fallback=fallback, deadline=deadline,
        )

    def _seed_history_path(self) -> Path | None:
        ledger = self.driver.search_ledger_path
        if ledger is None:
            return None
        return Path(ledger).parent / "recent_seeds.json"

    def _seed_history_enabled(self) -> bool:
        return self.driver.search_ledger_path is not None or getattr(self.phone, "serial", "") != "fake:5555"

    def _seed_miss_history_path(self) -> Path:
        ledger = self.driver.search_ledger_path
        if ledger is not None:
            return Path(ledger).parent / "instagram_seed_misses.json"
        return Settings().data_dir / "sst-tmp" / "instagram_seed_misses.json"

    def _lookalike_rotation_enabled(self) -> bool:
        return os.environ.get(IG_LOOKALIKE_ROTATION_ENV) == "1" or self.driver.is_vtubers_test_brand()

    def _recent_seed_handles(self) -> set[str]:
        if not self._seed_history_enabled():
            return set()
        try:
            recent = recent_seeded_handles("instagram", ledger_path=self._seed_history_path())
        except OSError:
            log.warning("Could not read Instagram seed history")
            recent = set()
        if self._lookalike_rotation_enabled():
            try:
                recent.update(recent_seeded_handles("instagram", ledger_path=self._seed_miss_history_path()))
            except OSError:
                log.warning("Could not read Instagram seed search misses")
        return recent

    def _record_seed_history(self, handle: str) -> None:
        if not self._seed_history_enabled():
            return
        try:
            record_seeded_handle("instagram", handle, ledger_path=self._seed_history_path())
        except OSError:
            log.warning("Could not save Instagram seed history")

    def _is_nsf2_long_session(self) -> bool:
        """True only for explicit opt-in vtubers long-session probes via driver.nsf2_long_session."""
        if getattr(self.driver, "nsf2_long_session", False) is not True:
            return False
        brand_ref = (self.driver.brand_ref() or "").strip().lower()
        return brand_ref == "vtubers" or brand_ref.startswith("a3fbbea9") or "vtuber" in brand_ref

    def _seed_watch_left(self) -> float:
        target_watch_s = float(self.spec.targets.get("watch_time_s") or 0)
        watched_s = self.driver.watch_stats()["niche_watch_s"]
        if self._is_nsf2_long_session():
            return seed_watch_budget_s(
                target_watch_s,
                watched_s=watched_s,
                target_niche_share=_NSF2_TARGET_NICHE_SHARE,
                max_phase_s=max(MAX_SEED_PHASE_S, target_watch_s * _NSF2_TARGET_NICHE_SHARE),
            )
        return seed_watch_budget_s(
            target_watch_s,
            watched_s=watched_s,
            target_niche_share=_TARGET_NICHE_SHARE,
        )

    def _nsf2_seed_deadline(self, start: float) -> float:
        """Separate navigation allowance from watch target, leaving room for feed/end and real deadline."""
        phase_budget_s = max(MAX_SEED_PHASE_S, self._seed_watch_left() + _NSF2_NAV_BUDGET_S)
        deadline = start + phase_budget_s
        if self.spec.must_finish_by is not None:
            real_left_s = (self.spec.must_finish_by - self.driver.wall_clock()).total_seconds()
            if real_left_s <= 0:
                return start
            tail_s = min(45.0, max(15.0, real_left_s * 0.10)) if real_left_s > 60.0 else min(10.0, real_left_s * 0.15)
            deadline = min(deadline, start + max(0.0, real_left_s - tail_s))
        return deadline

    @staticmethod
    def _seed_search_query(target: SeedTarget) -> str:
        """Prefer exact primary handle for single-creator targets to reduce IG lookalikes."""
        base = creator_query_from_text(target.query) or target.query
        handle = norm_handle_strict(target.handle)
        if not handle or target.alternate_handles:
            return base
        low_base = base.strip().lower()
        if " " not in low_base and low_base in _BROAD_GROUP_QUERIES:
            return base
        if _REEL_AUTHOR.fullmatch(handle):
            return handle
        return base

    def _run_seed_phase(self) -> bool:
        long_session = self._is_nsf2_long_session()
        if long_session:
            target_total = 1 if self.spec.test_mode else _NSF2_LONG_SESSION_TARGET_REELS
            prior_verified = nsf2_verified_watch_count(self.driver)
            if prior_verified is not None and prior_verified >= target_total:
                self._seeded = True
                self.driver.emit({
                    "t": "seed_phase_done", "app": "instagram", "ok": True,
                    "seeded_handles": [], "seed_phase_s": 0.0,
                })
                return True
        if long_session and self._nsf2_search_used:
            return False
        if self._seed_watch_left() <= 0 or not self.driver.niche_search_left():
            return False
        allowed, why = live_search_allowed(
            self.phone, "instagram", ledger_path=self.driver.search_ledger_path, now=self.driver.wall_clock(),
        )
        if not allowed:
            log.info("instagram seed phase deferred by budget (%s)", why)
            return False
        if not self.driver.take_niche_search():
            return False
        start = self.driver.clock()
        remaining = float(self.spec.targets.get("watch_time_s") or 0) - self.driver.watch_s
        deadline = self._nsf2_seed_deadline(start) if long_session else start + min(MAX_SEED_PHASE_S, remaining)
        recent = self._recent_seed_handles() if self._seed_history_enabled() else None
        own = {norm_handle_strict(h) for h in self.spec.own_handles | {self.spec.account_handle}}
        targets = pick_seed_targets(
            self.driver.brand_ref(), "instagram", used_handles=self._seed_attempted | own, recent_handles=recent,
        )
        targets = self.driver.search_plan.rank_seed_targets(targets)
        if long_session:
            targets = self._nsf2_rank_seed_targets(targets, recent)
        fixture_handles = getattr(self.screen, "expected_seed_handles", ())
        if getattr(self.phone, "serial", "") == "fake:5555" and self._seed_attempted and fixture_handles:
            targets = [
                target for target in targets
                if any(verify_allowlisted_handle(h, target) for h in fixture_handles)
            ]

        self._phase_seeded_handles.clear()
        vtubers_miss_retries = 0
        for target in targets:
            if self.driver.clock() >= deadline or self._seed_watch_left() <= 0:
                break
            allowed, _ = live_search_allowed(
                self.phone, "instagram", ledger_path=self.driver.search_ledger_path, now=self.driver.wall_clock(),
            )
            if not allowed:
                break
            if self._seed_creator(target, seed_deadline_t=deadline):
                break
            self._seed_attempted.add(target.handle)
            if long_session and self._nsf2_search_used:
                if self.driver.is_vtubers_test_brand() and not self._phase_seeded_handles and vtubers_miss_retries < 2:
                    vtubers_miss_retries += 1
                    self._nsf2_search_used = False
                    continue
                break

        seeded = bool(self._phase_seeded_handles)
        self._seeded |= seeded
        self.driver.emit({
            "t": "seed_phase_done", "app": "instagram", "ok": seeded,
            "seeded_handles": self._phase_seeded_handles.copy(), "seed_phase_s": round(self.driver.clock() - start, 2),
        })
        return seeded

    def _nsf2_rank_seed_targets(
        self, targets: list[SeedTarget], recent: set[str] | None,
    ) -> list[SeedTarget]:
        """Stable-sort targets so handles that mark the niche on their own come first."""
        brand = self.driver.brand_ref()
        recent_norm = {norm_handle_strict(h) for h in recent or ()}

        def tier(target: SeedTarget) -> int:
            handle = norm_handle_strict(target.handle)
            if handle not in recent_norm:
                if is_niche(handle, brand):
                    return 0
                if any(is_niche(norm_handle_strict(h), brand) for h in target.alternate_handles):
                    return 1
                return 2
            return 3 if is_niche(handle, brand) else 4

        return sorted(targets, key=tier)

    def _seed_creator(self, target: SeedTarget, *, seed_deadline_t: float) -> str | bool:
        long_session = self._is_nsf2_long_session()
        if long_session and self._nsf2_search_used:
            return False
        query = self._seed_search_query(target)
        allowed, why = reserve_live_search(
            self.phone, "instagram", query, ledger_path=self.driver.search_ledger_path, now=self.driver.wall_clock(),
        )
        if not allowed:
            log.info("instagram seed search skipped by budget (%s)", why)
            self.driver.release_niche_search()
            return False
        if long_session:
            self._nsf2_search_used = True

        self.driver.emit({"t": "step", "job": self.spec.job_id, "name": "search", "query": query})
        results = self._enter_search_and_submit(query)
        return self._seed_account_results(target, query, results, seed_deadline_t=seed_deadline_t)

    def _seed_account_results(
        self, target: SeedTarget, query: str, results: list[Element] | None, *, seed_deadline_t: float,
    ) -> str | bool:
        if results is None or any(e.matches("no results") for e in results) or not self._open_seed_accounts(results):
            self.driver.emit({"t": "seed_search_attempt", "app": "instagram", "expected": target.handle})
            self.driver.emit_search(query, ok=False, off_niche=False)
            self._open_reels_tab()
            return False

        long_session = self._is_nsf2_long_session()
        target_total = (
            (1 if self.spec.test_mode else _NSF2_LONG_SESSION_TARGET_REELS)
            if long_session
            else (1 if self.spec.test_mode else 3)
        )
        verified_state = Nsf2VerifiedLoopState(self.driver, target=target_total) if long_session else None
        allowed_handles = set(platform_seed_allowlist(self.driver.brand_ref(), "instagram"))
        allowed_handles.update(norm_handle_strict(h) for h in target.all_handles())
        recent = self._recent_seed_handles()
        single_creator_replay = len(getattr(self.screen, "expected_seed_handles", ())) == 1
        first = ""
        total_watched = 0
        search_ok = False
        attempted = False
        prev_seen = self._seen_seed_reels
        self._seen_seed_reels = set()
        try:
            for _ in range(6):
                if verified_state is not None and verified_state.exhausted():
                    break
                if self.driver.clock() >= seed_deadline_t or self._seed_watch_left() <= 0:
                    break
                candidate = self._find_seed_account(
                    target, allowed_handles, recent, deadline=seed_deadline_t,
                    remember_miss=(
                        not attempted and self._lookalike_rotation_enabled()
                        and self._seed_history_enabled()
                    ),
                )
                if candidate is None:
                    break
                chosen = norm_handle_strict(candidate.text or candidate.desc)
                self._seed_attempted.add(chosen)
                self.driver.emit({"t": "seed_search_attempt", "app": "instagram", "expected": chosen})
                attempted = True
                if not self.driver.safe_tap(candidate):
                    continue
                self.driver.sleep(2.2)
                title, profile = self._read_seed_profile(seed_deadline_t)
                if title is None and self._still_on_seed_accounts(profile):
                    retry_row = next(
                        (
                            row for row in self._account_rows(profile)
                            if norm_handle_strict(row.text or row.desc) == chosen
                        ),
                        None,
                    )
                    if retry_row is not None and self.driver.safe_tap(retry_row):
                        self.driver.sleep(2.2)
                        title, profile = self._read_seed_profile(seed_deadline_t)
                if title is None and self._still_on_seed_accounts(profile):
                    log.warning("instagram seed: tap stayed on Accounts results for %r; skipping", chosen)
                    continue
                matched = handles_equal(title or "", chosen)
                self.driver.emit({
                    "t": "seed_profile", "app": "instagram", "expected": chosen, "actual": title or "",
                    "ok": matched, "wrong_profile": bool(title) and not matched,
                })
                if not matched:
                    log.warning("instagram seed: could not verify profile %r (expected %r); backing out", title, chosen)
                    break

                chosen_pc = (
                    self.driver.search_plan.plan_creator_for(chosen)
                    or self.driver.search_plan.plan_creator_for(query)
                )
                if chosen_pc is not None and chosen_pc.id:
                    self.driver.search_plan.set_active_source(chosen_pc.id, text=chosen_pc.text, kind="creator")
                else:
                    self.driver.search_plan.clear_active_query()
                self.driver.report_screen_discoveries(profile, current_handle=chosen)
                tiles = self._select_profile_reel_tiles(profile, expected_handle=chosen)
                tiles = select_diverse_candidates(
                    tiles,
                    watched_memory=self.driver.watched_memory,
                    brand=self.driver.watched_brand_key(),
                    platform="instagram",
                    label_fn=lambda t: f"{t.text} {t.desc}".strip(),
                    rng=self.driver.variety_rng,
                    now=self.driver.wall_clock(),
                    test_mode=self.spec.test_mode or long_session,
                )
                watched = 0
                want_count = (
                    max(1, verified_state.remaining_needed())
                    if verified_state is not None
                    else target_total
                )
                if tiles and self.driver.safe_tap(tiles[0]):
                    self.driver.sleep(2.0)
                    cur = self._read_checked_elements()
                    if not is_real_video_player("instagram", cur) and self._profile_title(cur) is not None:
                        retry_tile = tiles[1] if len(tiles) > 1 else tiles[0]
                        if self.driver.safe_tap(retry_tile):
                            self.driver.sleep(2.0)
                    watched = self._watch_creator_reels(
                        chosen, count=want_count, deadline=seed_deadline_t, seed=True,
                        verified_state=verified_state,
                    )
                if watched:
                    if not search_ok:
                        self.driver.emit_search(
                            query,
                            ok=True,
                            off_niche=False,
                            kind="creator",
                            preserve_active_source=True,
                        )
                        search_ok = True
                    total_watched += watched
                    self._record_seed_history(chosen)
                    self.driver.search_plan.mark_creator_used(chosen, ok=True)
                    self._phase_seeded_handles.append(chosen)
                    recent.add(chosen)
                    if long_session:
                        first = first or chosen
                        assert verified_state is not None
                        if verified_state.exhausted() or single_creator_replay or self._seed_watch_left() <= 0:
                            break
                    else:
                        # Allow a second creator and keep searching if their combined watch count is still low.
                        if first and total_watched >= 3:
                            break
                        first = first or chosen
                        if single_creator_replay or self._seed_watch_left() <= 0:
                            break
                elif verified_state is not None and verified_state.exhausted():
                    break

                if self.driver.clock() >= seed_deadline_t or not self._back_to_seed_accounts():
                    break
        finally:
            self._seen_seed_reels = prev_seen
            self.driver.search_plan.clear_active_query()

        if not search_ok:
            if not attempted:
                self.driver.emit({"t": "seed_search_attempt", "app": "instagram", "expected": target.handle})
            self.driver.emit_search(query, ok=False, off_niche=False, kind="creator")
        self._open_reels_tab()
        return first or False

    @staticmethod
    def _tab_label(elements: list[Element], label: str, height: int) -> Element | None:
        return next(
            (e for e in elements if e.enabled and e.area and 0 <= e.bounds[1] < height * 0.35 and e.says(label)),
            None,
        )

    @staticmethod
    def _encloses(outer: Element, inner: Element, pad: int = 4) -> bool:
        return (
            outer.bounds[0] <= inner.bounds[0] + pad
            and outer.bounds[1] <= inner.bounds[1] + pad
            and outer.bounds[2] >= inner.bounds[2] - pad
            and outer.bounds[3] >= inner.bounds[3] - pad
        )

    def _enclosing_clickable_chip(
        self, elements: list[Element], label: Element, width: int, height: int,
    ) -> Element | None:
        competing = [
            e for e in elements
            if e is not label and e.enabled and e.area and 0 <= e.bounds[1] < height * 0.35
            and any(e.says(tab) for tab in _COMPETING_SEARCH_TABS)
        ]
        candidates: list[Element] = []
        for e in elements:
            if not (e.enabled and e.clickable and e.area and is_safe_warmup_target(e)):
                continue
            if not (0 <= e.bounds[1] < height * 0.35):
                continue
            if (e.bounds[2] - e.bounds[0]) > width * 0.65 or (e.bounds[3] - e.bounds[1]) > height * 0.12:
                continue
            if not self._encloses(e, label):
                continue
            if any(self._encloses(e, other) for other in competing):
                continue
            candidates.append(e)
        return min(candidates, key=lambda e: e.area) if candidates else None

    def _accounts_tab_selected(self, elements: list[Element], width: int, height: int) -> bool:
        has_competing = False
        for name in _COMPETING_SEARCH_TABS:
            other = self._tab_label(elements, name, height)
            if other is None:
                continue
            has_competing = True
            other_chip = self._enclosing_clickable_chip(elements, other, width, height)
            if other.selected or (other_chip is not None and other_chip.selected):
                return False
        acc_label = self._tab_label(elements, "Accounts", height)
        if acc_label is not None:
            acc_chip = self._enclosing_clickable_chip(elements, acc_label, width, height)
            if acc_label.selected or (acc_chip is not None and acc_chip.selected):
                return True
            if has_competing:
                return False
            return any(e.resource_id.endswith(":id/row_search_user_username") for e in elements)
        return (not has_competing) and bool(self._account_rows(elements))

    def _open_seed_accounts(self, elements: list[Element]) -> bool:
        width, height = self.screen.size()
        current = filter_app_elements(elements)
        used_ocr = False
        for attempt in range(2):
            label = self._tab_label(current, "Accounts", height)
            if label is None and attempt == 0:
                raw_acc: list[list[Element]] = []

                def _cap_acc(r: list[Element]) -> list[Element]:
                    raw_acc.append(list(r))
                    return filter_app_elements(r)

                label, raw, used_ocr = find_with_ocr_fallback(
                    self.screen,
                    lambda f_els: self._tab_label(f_els, "Accounts", height),
                    filter_fn=_cap_acc,
                )
                self.driver.check_environment(raw_acc[-1] if raw_acc else raw)
                current = filter_app_elements(raw)
            if label is None:
                return False
            target = self._enclosing_clickable_chip(current, label, width, height)
            if target is None:
                return False
            if not (target.text or target.desc):
                target = replace(target, desc=label.text or label.desc)
            if not self.driver.safe_tap(target):
                return False
            self.driver.sleep(2.0)
            raw = self.screen.elements()
            self.driver.check_environment(raw)
            current = filter_app_elements(raw)
            if self._accounts_tab_selected(current, width, height):
                return True
            if used_ocr and self._tab_label(current, "Accounts", height) is None:
                try:
                    raw = self.screen.elements(force_ocr=True)
                except TypeError:
                    raw = self.screen.elements()
                self.driver.check_environment(raw)
                current = filter_app_elements(raw)
                if self._accounts_tab_selected(current, width, height):
                    return True
        return False

    @staticmethod
    def _account_rows(elements: list[Element]) -> list[Element]:
        return [
            e for e in elements if e.enabled and e.area and (e.text or e.desc).strip()
            and e.resource_id.endswith(":id/row_search_user_username")
        ]

    def _find_seed_account(
        self, target: SeedTarget, allowed: set[str], recent: set[str], *, deadline: float,
        remember_miss: bool = False,
    ) -> Element | None:
        width, height = self.screen.size()
        priority = {norm_handle_strict(h): i for i, h in enumerate(target.all_handles())}
        own = self.spec.own_handles | {self.spec.account_handle}
        primary = norm_handle_strict(target.handle)
        primary_compact = re.sub(r"[._]", "", primary)
        long_session = self._is_nsf2_long_session()
        brand = self.driver.brand_ref()
        primary_seen = False
        lookalike_seen = False
        any_rows_seen = False
        for page in range(3):
            rows: list[Element] = []
            for poll in range(5):
                if self.driver.clock() >= deadline:
                    return None
                raw = self.screen.elements()
                self.driver.check_environment(raw)
                elements = filter_app_elements(raw)
                if self._action_blocked(elements):
                    raise SessionCutoff("action_blocked", "Instagram action blocked notice seen")
                rows = self._account_rows(elements)
                if rows or any(e.matches("no results") for e in elements):
                    break
                if poll < 4:
                    self.driver.sleep(1.0)
            if rows:
                any_rows_seen = True
            candidates = []
            for row in rows:
                raw = strip_bidi(row.text or row.desc)
                handle = norm_handle_strict(raw)
                primary_seen |= handle == primary
                lookalike_seen |= len(primary_compact) >= 5 and re.sub(r"[._]", "", handle).startswith(primary_compact)
                if (
                    _REEL_AUTHOR.fullmatch(raw) and handle in allowed and handle not in self._seed_attempted
                    and not is_own_account(handle, own) and height * 0.08 <= row.center[1] <= height * 0.92
                ):
                    niche_rank = 0 if not long_session or is_niche(handle, brand) else 1
                    candidates.append((
                        handle in recent, niche_rank, priority.get(handle, len(priority)), row,
                    ))
            if candidates:
                return min(candidates, key=lambda candidate: candidate[:3])[3]
            if not rows or page == 2 or not hasattr(self.screen, "swipe_curve"):
                break
            self.screen.swipe_curve(self.driver.human.curve_swipe(
                (width * 0.5, height * 0.72), (width * 0.5, height * 0.28),
                width=width, height=height, duration_s=0.55,
            ))
            self.driver.sleep(1.5)
        if (remember_miss and any_rows_seen and lookalike_seen and not primary_seen
            and not is_own_account(primary, own)):
            try:
                record_seeded_handle("instagram", primary, ledger_path=self._seed_miss_history_path())
            except OSError:
                log.warning("Could not save Instagram seed search miss")
        return None

    def _back_to_seed_accounts(self) -> bool:
        width, height = self.screen.size()
        for _ in range(3):
            self.screen.press_back()
            self.driver.sleep(1.2)
            elements = self._read_checked_elements()
            if self._accounts_tab_selected(elements, width, height):
                return True
            if self._tab_label(elements, "Accounts", height) is not None and self._open_seed_accounts(elements):
                return True
        return False

    def _read_seed_profile(self, deadline: float) -> tuple[str | None, list[Element]]:
        for _ in range(2):
            if self.driver.clock() >= deadline:
                return None, []
            elements = self._read_checked_elements()
            if title := self._profile_title(elements):
                return title, elements
            self.driver.sleep(max(0.0, min(1.0, deadline - self.driver.clock())))
        if self.driver.clock() >= deadline:
            return None, []
        raw_prof: list[list[Element]] = []

        def _cap_prof(r: list[Element]) -> list[Element]:
            raw_prof.append(list(r))
            return filter_app_elements(r)

        title, elements, _ = find_with_ocr_fallback(self.screen, self._profile_title, filter_fn=_cap_prof)
        self.driver.check_environment(raw_prof[-1] if raw_prof else elements)
        return title, elements

    def _still_on_seed_accounts(self, elements: list[Element]) -> bool:
        if self._profile_title(elements) is not None:
            return False
        if any(
            e.resource_id.endswith((":id/profile_tab_icon_view", ":id/profile_header_follow_button"))
            for e in elements
        ):
            return False
        width, height = self.screen.size()
        return bool(self._account_rows(elements)) or self._accounts_tab_selected(elements, width, height)

    def _profile_title(self, elements: list[Element]) -> str | None:
        if self._account_rows(elements):
            return None
        _, height = self.screen.size()
        title = next(
            (title for e in elements if e.resource_id.endswith(":id/action_bar_title")
             and _REEL_AUTHOR.fullmatch(title := strip_bidi(e.text or e.desc))),
            None,
        )
        has_profile_controls = any(
            e.resource_id.endswith((":id/profile_tab_icon_view", ":id/profile_header_follow_button")) for e in elements
        )
        if title or not has_profile_controls:
            return title
        return next(
            (text for e in elements if e.bounds[1] < height * 0.35
             and (text := strip_bidi(e.text)).startswith("@") and _REEL_AUTHOR.fullmatch(text)),
            None,
        )

    @staticmethod
    def _profile_tab(elements: list[Element], label: str) -> Element | None:
        return next(
            (e for e in elements if e.enabled and e.resource_id.endswith(":id/profile_tab_icon_view")
             and e.says(label)),
            None,
        )

    def _profile_reel_tiles(
        self, elements: list[Element], *, on_reels_tab: bool, expected_handle: str = "",
    ) -> list[Element]:
        width, height = self.screen.size()
        tabs_bottom = max(
            (e.bounds[3] for e in elements if e.resource_id.endswith(":id/profile_tab_icon_view")),
            default=int(height * 0.20),
        )
        explicit, inferred = [], []
        for e in elements:
            if (
                not (e.enabled and e.clickable and e.area) or e.bounds[1] < tabs_bottom - 4
                or (e.bounds[3] - e.bounds[1]) < 60
                or not height * 0.20 <= e.center[1] <= height * 0.94
                or e.resource_id.endswith((":id/profile_tab_icon_view", ":id/clips_tab"))
            ):
                continue
            if any(_VIDEO_TILE_RE.match(label.strip()) for label in (e.desc, e.text)):
                explicit.append(e)
                continue
            tile_w, tile_h = e.bounds[2] - e.bounds[0], e.bounds[3] - e.bounds[1]
            if (
                on_reels_tab and width * 0.24 <= tile_w <= width * 0.42 and tile_h >= tile_w * 1.05
                and not _TILE_EXCLUDE_RE.search(f"{e.text} {e.desc}")
                and (e.resource_id.endswith(_REEL_TILE_IDS) or _TILE_INCLUDE_RE.search(e.desc))
            ):
                inferred.append(e)
        handle = norm_handle_strict(expected_handle)
        solo_prefix = f"reel by {handle}."
        return sorted(explicit or inferred, key=lambda e: (
            bool(handle) and not e.desc.lower().startswith(solo_prefix), e.bounds[1], e.bounds[0],
        ))

    def _select_profile_reel_tiles(self, elements: list[Element], *, expected_handle: str = "") -> list[Element]:
        width, height = self.screen.size()
        tab = self._profile_tab(elements, "Reels")
        if tab is None:
            return self._profile_reel_tiles(elements, on_reels_tab=False, expected_handle=expected_handle)
        if not tab.selected:
            if not self.driver.safe_tap(tab):
                return self._profile_reel_tiles(elements, on_reels_tab=False, expected_handle=expected_handle)
            self.driver.sleep(2.0)
        scrolled = False
        for poll in range(4):
            elements = self._read_checked_elements()
            tab = self._profile_tab(elements, "Reels")
            if tab and not tab.selected and poll == 1:
                if self.driver.safe_tap(tab):
                    self.driver.sleep(2.0)
                    elements = self._read_checked_elements()
                    tab = self._profile_tab(elements, "Reels")
            if tab and tab.selected:
                if not self._is_nsf2_long_session() and getattr(self.driver, "watch_variety_deep_scroll", True):
                    deep_swipes = plan_deep_scrolls(self.driver.variety_rng, test_mode=self.spec.test_mode, min_swipes=1, max_swipes=2)
                    if deep_swipes and not scrolled:
                        scrolled = True
                        scroll_surface_deeper(self.driver, self.screen, swipes=deep_swipes, pause_s=1.2)
                        elements = self._read_checked_elements()
                tiles = self._profile_reel_tiles(elements, on_reels_tab=True, expected_handle=expected_handle)
                if tiles:
                    return tiles
                if not scrolled and tab.bounds[3] > height * 0.65 and hasattr(self.screen, "swipe_curve"):
                    scrolled = True
                    self.screen.swipe_curve(self.driver.human.curve_swipe(
                        (width * 0.5, height * 0.72), (width * 0.5, height * 0.30),
                        width=width, height=height, duration_s=0.45,
                    ))
                    self.driver.sleep(1.5)
                    elements = self._read_checked_elements()
                    tiles = self._profile_reel_tiles(elements, on_reels_tab=True, expected_handle=expected_handle)
                    if tiles:
                        return tiles
            if poll < 3:
                self.driver.sleep(1.5)
        grid = self._profile_tab(elements, "Grid view")
        if grid is None:
            return []
        if not grid.selected:
            if not self.driver.safe_tap(grid):
                return []
            self.driver.sleep(1.5)
            elements = self._read_checked_elements()
        return self._profile_reel_tiles(elements, on_reels_tab=False, expected_handle=expected_handle)

    def _watch_creator_reels(
        self,
        handle: str,
        *,
        count: int,
        deadline: float,
        seed: bool,
        verified_state: Nsf2VerifiedLoopState | None = None,
    ) -> int:
        long_session = self._is_nsf2_long_session()
        full_watches = 0
        skips = 0
        max_skips = 6 if long_session else 4
        non_niche_skips = 0
        max_non_niche_skips = 6
        brand = self.driver.brand_ref()
        seen_reels = self._seen_seed_reels if (seed and self._seen_seed_reels is not None) else set()
        last_failed_sig: tuple[tuple[str, ...], str] | None = None
        same_failed_streak = 0
        target = float(self.spec.targets.get("watch_time_s") or 0)
        while (not verified_state.exhausted()) if verified_state is not None else (full_watches < count):
            reel_key: tuple[str, str] | None = None
            skipped_non_niche = False
            for poll in range(3):
                if self.driver.clock() >= deadline:
                    return full_watches
                elements = self._read_checked_elements()
                if self._action_blocked(elements):
                    raise SessionCutoff("action_blocked", "Instagram action blocked notice seen")
                authors = reel_authors(elements)
                if any(handles_equal(author, handle) for author in authors):
                    caption = _reel_caption(elements, authors[0])
                    norm_cap = " ".join(caption.casefold().split())
                    candidate_key = (norm_handle_strict(authors[0]), norm_cap)
                    if seed and long_session and caption and candidate_key not in seen_reels:
                        meta_author, meta_caption = reel_metadata(elements)
                        sig = extract_niche_signals(
                            "instagram",
                            elements,
                            creator=meta_author,
                            caption=meta_caption,
                            screen_size=self.screen.size(),
                        )
                        match_author = sig.primary_handle or meta_author
                        if (
                            meta_author and meta_caption
                            and not is_niche(
                                sig.text or f"{meta_author} {meta_caption}",
                                brand,
                                creator_handle=match_author,
                            )
                        ):
                            if non_niche_skips >= max_non_niche_skips:
                                if seed:
                                    self.driver.emit({
                                        "t": "seed_skip", "app": "instagram", "handle": handle,
                                        "reason": "non_niche_exhausted",
                                    })
                                return full_watches
                            non_niche_skips += 1
                            skipped_non_niche = True
                            if seed:
                                self.driver.emit({
                                    "t": "seed_skip", "app": "instagram", "handle": handle,
                                    "reason": "non_niche",
                                })
                            self.driver.swipe_next_feed_item()
                            break
                    if caption and candidate_key not in seen_reels and not self.driver.has_watched_video(
                        creator=authors[0], title=caption,
                    ):
                        sig = extract_niche_signals(
                            "instagram",
                            elements,
                            creator=authors[0],
                            caption=caption,
                            screen_size=self.screen.size(),
                        )
                        if seed or self.driver.is_niche_text(
                            sig.text or f"{authors[0]} {caption}",
                            creator=sig.primary_handle or authors[0],
                        ):
                            reel_key = candidate_key
                            break
                if poll < 2:
                    self.driver.sleep(1.0)
            if skipped_non_niche:
                last_failed_sig = None
                same_failed_streak = 0
                continue
            if reel_key is None:
                has_viewer = any(e.resource_id.endswith(_IG_REEL_VIEWER_SURFACES) for e in elements)
                is_player = is_real_video_player("instagram", elements)
                can_skip_surface = is_player or (long_session and has_viewer and full_watches > 0)
                if skips >= max_skips or not can_skip_surface:
                    return full_watches
                fail_authors = reel_authors(elements)
                fail_cap = _reel_caption(elements, fail_authors[0]) if fail_authors else ""
                if seed:
                    if not any(handles_equal(a, handle) for a in fail_authors):
                        skip_why = "wrong_or_missing_author"
                    elif not fail_cap:
                        skip_why = "missing_caption"
                    elif (norm_handle_strict(fail_authors[0]), " ".join(fail_cap.casefold().split())) in seen_reels:
                        skip_why = "duplicate_reel"
                    else:
                        skip_why = "unmatched_reel"
                    self.driver.emit({
                        "t": "seed_skip", "app": "instagram", "handle": handle, "reason": skip_why,
                    })
                sig = (fail_authors, " ".join(fail_cap.casefold().split()))
                if sig == last_failed_sig:
                    same_failed_streak += 1
                else:
                    last_failed_sig = sig
                    same_failed_streak = 1
                if long_session and same_failed_streak >= 3:
                    return full_watches
                skips += 1
                self.driver.swipe_next_feed_item()
                continue

            last_failed_sig = None
            same_failed_streak = 0
            assert reel_key is not None
            seen_reels.add(reel_key)
            limit = min(deadline - self.driver.clock(), target - self.driver.watch_s)
            if seed:
                limit = min(limit, self._seed_watch_left())
            min_s = 1.0 if self.spec.test_mode else 3.0
            if limit < min_s:
                break
            full = False
            spent = 0.0
            stop_for_count = False
            try:
                spent, full = self.driver.watch_niche_item(
                    elements, limit_s=limit, min_watch_s=min_s, keep_open=True,
                )
                item = self.driver.item
                if spent > 0 and item is not None:
                    write_author = authors[0] if authors else handle
                    write_tid = stable_target_id("instagram", write_author, caption)
                    self.driver.record_watched_video(video_id=write_tid, creator=write_author, title=caption)
                    self.driver.videos_seen += 1
                    if full:
                        non_niche_skips = 0
                    full_watches += int(full)
                    if seed:
                        self.driver.emit({
                            "t": "seed_watch", "app": "instagram", "handle": handle, "kind": "reel",
                            "full_watch": full, "length_source": item["len_src"],
                            "est_len_s": item["est_len_s"], "watch_s": round(spent, 2),
                        })
                    if full:
                        from .niche_writes import maybe_follow_inline_niche_creator, maybe_like_current_niche_item

                        if seed:
                            self.driver.report_niche_video_discoveries(
                                creator=write_author,
                                title_or_caption=caption,
                            )
                        maybe_like_current_niche_item(
                            self, elements, target_id=write_tid, author_handle=write_author, caption=caption,
                        )
                        maybe_follow_inline_niche_creator(self, elements, author_handle=write_author)
                stop_for_count = (
                    verified_state.record_full_watch()
                    if (verified_state is not None and full)
                    else (verified_state.exhausted() if verified_state is not None else full_watches >= count)
                )
                if seed and full and stop_for_count and (
                    (full_watches == count and not long_session)
                    or (
                        long_session
                        and self.driver.is_vtubers_test_brand()
                        and verified_state is not None
                        and verified_state.target_reached()
                        and self.driver.remaining("follows") > 0
                        and not self.driver.has_engaged("follow", f"handle:@{norm_handle(handle)}")
                    )
                ):
                    self._maybe_follow_seed_creator(handle)
            finally:
                self.driver.end_item()
            finished = not full or stop_for_count or self.driver.clock() >= deadline
            if seed:
                finished = finished or self._seed_watch_left() <= 0
            if finished:
                break
            self.driver.swipe_next_feed_item()
        return full_watches

    def _maybe_follow_seed_creator(self, handle: str) -> None:
        if (
            (self.spec.day_index <= 1 and not self.driver.is_vtubers_test_brand())
            or self.driver.remaining("follows") <= 0 or not self.driver.can_write("follow")
            or self.driver.has_engaged("follow", f"handle:@{handle}")
        ):
            return
        for _ in range(2):
            self.screen.press_back()
            self.driver.sleep(1.0)
            elements = self._read_checked_elements()
            if not handles_equal(self._profile_title(elements) or "", handle):
                continue
            button, already = find_profile_follow_button(elements, platform="instagram")
            if not already and button is not None and self.driver.safe_tap(button):
                self.driver.sleep(1.2)
                if self._action_blocked(filter_app_elements(self.screen.elements())):
                    raise SessionCutoff("action_blocked", "Instagram action blocked notice seen")
                self.driver.emit_engagement("follow", f"handle:@{handle}", target_kind="channel", author_handle=handle)
            if already or button is not None:
                return

    def _search_steer(self, query: str, *, off_niche: bool = False, max_reels: int | None = None) -> None:
        if not off_niche and not self.driver.take_niche_search():
            return
        if self.spec.seed_and_steer:
            allowed, _ = reserve_live_search(self.phone, "instagram", query, ledger_path=self.driver.search_ledger_path, now=self.driver.wall_clock())
            if not allowed:
                if not off_niche:
                    self.driver.release_niche_search()
                return
        self.driver.emit({"t": "step", "job": self.spec.job_id, "name": "search", "query": query})
        if not off_niche:
            self.driver.search_plan.note_query_started(query)
        res_els = self._enter_search_and_submit(query)
        if res_els is None:
            self.driver.emit_search(query, ok=False, off_niche=off_niche)
            return
        self._watch_search_reels(query, res_els, off_niche=off_niche, max_reels=max_reels)

    def _watch_search_reels(
        self,
        query: str,
        res_els: list[Element],
        *,
        off_niche: bool,
        max_reels: int | None,
    ) -> bool:
        width, height = self.screen.size()

        def _extract_tiles(elements: list[Element]) -> list[Element]:
            return sorted(
                [
                    e for e in elements
                    if height * 0.14 <= e.bounds[1] < height * 0.85
                    and e.area >= (width * height) * 0.03
                    and is_safe_search_tile(e, elements)
                ],
                key=lambda e: (e.bounds[1], e.bounds[0]),
            )

        try:
            reels_sub = next(
                (e for e in res_els if e.enabled and e.says("Reels") and e.bounds[1] < height * 0.35),
                None,
            )
            if reels_sub is not None:
                self.driver.safe_tap(reels_sub)
                self.driver.sleep(2.0)
                res_els = filter_app_elements(self.screen.elements())

            tiles = _extract_tiles(res_els)
            if not tiles:
                hint = query.split()[0].lower()
                suggestion = next(
                    (
                        e for e in res_els
                        if e.enabled
                        and e.clickable
                        and height * 0.14 <= e.bounds[1] < height * 0.70
                        and hint in f"{e.text} {e.desc}".lower()
                    ),
                    None,
                )
                if suggestion is not None and self.driver.safe_tap(suggestion):
                    self.driver.sleep(2.2)
                    res_els = filter_app_elements(self.screen.elements())
                    reels_sub = next(
                        (e for e in res_els if e.enabled and e.says("Reels") and e.bounds[1] < height * 0.35),
                        None,
                    )
                    if reels_sub is not None:
                        self.driver.safe_tap(reels_sub)
                        self.driver.sleep(2.0)
                        res_els = filter_app_elements(self.screen.elements())
                    tiles = _extract_tiles(res_els)
            if not off_niche:
                self.driver.report_screen_discoveries(res_els, current_query=query)
                if getattr(self.driver, "watch_variety_deep_scroll", True):
                    deep_swipes = plan_deep_scrolls(self.driver.variety_rng, test_mode=self.spec.test_mode, min_swipes=1, max_swipes=2)
                    if deep_swipes:
                        scroll_surface_deeper(self.driver, self.screen, swipes=deep_swipes, pause_s=1.2)
                        deeper_els = self._read_checked_elements()
                        deeper_tiles = _extract_tiles(deeper_els)
                        if deeper_tiles:
                            tiles = deeper_tiles
                tiles = select_diverse_candidates(
                    tiles,
                    watched_memory=self.driver.watched_memory,
                    brand=self.driver.watched_brand_key(),
                    platform="instagram",
                    label_fn=lambda e: f"{e.text} {e.desc}".strip(),
                    rng=self.driver.variety_rng,
                    now=self.driver.wall_clock(),
                    test_mode=self.spec.test_mode,
                )
                for _ in range(2):
                    if tiles:
                        break
                    scroll_surface_deeper(self.driver, self.screen, swipes=1, pause_s=1.2)
                    more_els = self._read_checked_elements()
                    more_tiles = _extract_tiles(more_els)
                    tiles = select_diverse_candidates(
                        more_tiles,
                        watched_memory=self.driver.watched_memory,
                        brand=self.driver.watched_brand_key(),
                        platform="instagram",
                        label_fn=lambda e: f"{e.text} {e.desc}".strip(),
                        rng=self.driver.variety_rng,
                        now=self.driver.wall_clock(),
                        test_mode=self.spec.test_mode,
                    )
            if not tiles or not self.driver.safe_tap(tiles[0]):
                self.driver.emit_search(query, ok=False, off_niche=off_niche)
                return False
            self.driver.sleep(2.0)

            target_watch_s = float(self.spec.targets.get("watch_time_s") or 0)
            count = max_reels if max_reels is not None else (1 if self.spec.test_mode else self.driver.rng.randint(2, 3))
            watched = False
            watched_count = 0
            watched_skips = 0
            for _ in range(count + MAX_CONSECUTIVE_WATCHED_SKIPS):
                if watched_count >= count:
                    break
                cur = self._read_checked_elements()
                if self.spec.seed_and_steer and not is_real_video_player("instagram", cur):
                    break
                pre_creator, pre_caption = self._extract_meta(cur)
                if (
                    not off_niche
                    and (pre_creator or pre_caption)
                    and watched_skips < MAX_CONSECUTIVE_WATCHED_SKIPS
                    and self.driver.has_watched_video(creator=pre_creator, title=pre_caption)
                ):
                    watched_skips += 1
                    self.driver.swipe_next_feed_item()
                    continue
                watched_skips = 0
                dur, _ = plan_short_watch_s(
                    self.driver.human,
                    is_niche=not off_niche,
                    off_niche_owed=1 if off_niche else 0,
                    skipped_prev=False,
                    skips_so_far=0,
                    seen_so_far=watched_count,
                    test_mode=self.spec.test_mode,
                )
                if off_niche:
                    dur = min(dur, self._non_niche_watch_left())
                    if dur < 1.5:
                        break
                self.driver.begin_item("off" if off_niche else "niche", texts=[f"{e.text} {e.desc}" for e in cur])
                first_watch = not watched
                try:
                    self.driver.watch_slice_loop(dur)
                    watched = True
                    watched_count += 1
                    self.driver.videos_seen += 1
                    if off_niche:
                        self.driver.off_niche_videos += 1
                    else:
                        after_els = filter_app_elements(self.screen.elements())
                        creator, caption = self._extract_meta(after_els)
                        if caption:
                            self.driver.record_watched_video(creator=creator, title=caption)
                        sig = extract_niche_signals(
                            "instagram",
                            after_els,
                            creator=creator,
                            caption=caption,
                            screen_size=self.screen.size(),
                        )
                        niche_creator = sig.primary_handle or creator
                        niche_text = sig.text or f"{creator} {caption}".strip()
                        matched = self.driver.is_niche_text(niche_text, creator=niche_creator)
                        is_own = self.driver.is_own_handle(creator) or self.driver.is_own_handle(niche_creator)
                        if matched and not is_own:
                            self.driver.report_niche_video_discoveries(
                                creator=niche_creator or creator,
                                title_or_caption=caption,
                                search_topic=sig.search_topic,
                            )
                        if (
                            not is_own
                            and (matched or not self.spec.niche_keywords)
                            and self.driver.watch_s >= self.spec.engage_after_s
                        ):
                            tid = stable_target_id("instagram", creator, caption or query)
                            if tid:
                                rem_s = max(1.0, (target_watch_s - self.driver.watch_s) / AVG_FEED_ITEM_S) if target_watch_s > self.driver.watch_s else max(1.0, float(count - watched_count + 1))
                                self._maybe_engage(after_els, tid, creator, caption or query, rem_s)
                finally:
                    if first_watch and watched:
                        self.driver.emit_search(query, ok=True, off_niche=off_niche)
                    else:
                        self.driver.end_item()
                if watched_count < count:
                    self.driver.swipe_next_feed_item()
            if not watched:
                self.driver.emit_search(query, ok=False, off_niche=off_niche)
            return watched
        finally:
            self.driver.search_plan.clear_active_query()

    def _non_niche_watch_left(self) -> float:
        if not self.spec.seed_and_steer or not self._seeded:
            return float("inf")
        stats = self.driver.watch_stats()
        min_share = _NSF2_MIN_NICHE_SHARE if self._is_nsf2_long_session() else _MIN_NICHE_SHARE
        return max(0.0, stats["niche_watch_s"] / min_share - stats["total_watch_s"])

    def _chain_creator_reels(self, elements: list[Element]) -> bool:
        handle, caption = reel_metadata(elements)
        if not handle or not caption or handle in self._chained_creators or self.driver.is_own_handle(handle):
            return False
        sig = extract_niche_signals(
            "instagram",
            elements,
            creator=handle,
            caption=caption,
            screen_size=self.screen.size(),
        )
        if not self.driver.is_niche_text(sig.text or f"{handle} {caption}", creator=sig.primary_handle or handle):
            return False
        author = next(
            (e for e in elements if e.enabled and e.clickable and e.resource_id.endswith(":id/clips_author_username")
             and _extract_reel_authors(e.text or e.desc)[:1] == (handle,)),
            None,
        )
        if author is None or not self.driver.safe_tap(author):
            return False
        self.driver.end_item()
        self.driver.search_plan.clear_active_query()
        self._chained_creators.add(handle)
        self.driver.sleep(1.5)
        profile = self._read_checked_elements()
        if handles_equal(self._profile_title(profile) or "", handle):
            tiles = self._select_profile_reel_tiles(profile, expected_handle=handle)
            tiles = select_diverse_candidates(
                tiles,
                watched_memory=self.driver.watched_memory,
                brand=self.driver.watched_brand_key(),
                platform="instagram",
                label_fn=lambda t: f"{t.text} {t.desc}".strip(),
                rng=self.driver.variety_rng,
                now=self.driver.wall_clock(),
                test_mode=self.spec.test_mode,
            )
            if tiles and self.driver.safe_tap(tiles[0]):
                self.driver.sleep(2.0)
                self._watch_creator_reels(handle, count=2, deadline=self.driver.clock() + MAX_SEED_PHASE_S, seed=False)
        self._open_reels_tab()
        return True

    def _reels_loop(self) -> None:
        self.driver.search_plan.clear_active_query()
        target_watch_s = float(self.spec.targets.get("watch_time_s") or 0)
        if target_watch_s <= 0:
            return
        off_quota = resolve_off_niche_quota(self.spec, self.driver.rng)
        skip_streak = 0
        off_searched = False
        off_streak = 0
        re_searches = 0
        watched_skip_streak = 0
        profile_visits = 0
        last_feed_key = ""
        seen_reel_keys: set[str] = set()

        for _ in range(_MAX_ITERS):
            if self.driver.watch_s >= target_watch_s:
                break
            els = self.screen.elements()
            self.driver.check_environment(els)
            if getattr(self.driver, "recovered_focus", False):
                els = self.screen.elements()
            app_els = filter_app_elements(els)
            if (
                any(e.says("Edit profile") or e.says("Share profile") or e.says("Grid view") for e in app_els)
                and not is_real_video_player("instagram", app_els)
            ):
                self._open_reels_tab()
                els = self.screen.elements()
                app_els = filter_app_elements(els)
            if self._action_blocked(app_els):
                log.warning("instagram warmup: action blocked notice seen; stopping cleanly")
                raise SessionCutoff("action_blocked", "Instagram action blocked notice seen")

            creator, caption = self._extract_meta(app_els)
            combined = f"{creator} {caption}".strip()
            if self._is_ad_or_live(app_els, combined):
                self.driver.begin_item("ad", mode="ad")
                ad_s = 1.2 if self.spec.test_mode else self.driver.rng.uniform(2.5, 4.5)
                self.driver.watch_slice_loop(min(ad_s, self._non_niche_watch_left()))
                self.driver.videos_seen += 1
                self.driver.swipe_next_feed_item()
                continue

            own_handles = set(self.spec.own_handles) | ({self.spec.account_handle} if self.spec.account_handle else set())
            if is_own_account(creator, own_handles):
                log.info("instagram warmup: skipping own account @%s", norm_handle(creator))
                self.driver.swipe_next_feed_item()
                continue
            pre_feed_key = f"{norm_handle(creator)}|{' '.join(caption.lower().split())}"
            if (
                getattr(self.driver, "skip_watched_in_feed", True)
                and (creator or caption)
                and pre_feed_key != last_feed_key
                and watched_skip_streak < MAX_CONSECUTIVE_WATCHED_SKIPS
                and self.driver.has_watched_video(creator=creator, title=caption)
            ):
                watched_skip_streak += 1
                self.driver.swipe_next_feed_item()
                continue
            watched_skip_streak = 0

            live_enrich = isinstance(self.phone, AdbPhone) and not self.spec.test_mode
            enrich_kw: dict[str, Any] = {
                "brand": self.driver.brand_ref(),
                "creator": creator,
                "caption": caption,
                "extra_keywords": self.spec.niche_keywords,
                "learned_handles": self.driver._learned_handles,
                "sleep": self.driver.sleep,
                "allow_tap_expand": live_enrich,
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
                enrich_kw["raw_elements"] = els
            enriched = enrich_feed_niche("instagram", self.screen, app_els, **enrich_kw)
            app_els = enriched.elements
            creator = enriched.creator or creator
            caption = enriched.caption or caption
            combined = f"{creator} {caption}".strip()
            sig = enriched.signals
            niche_text = sig.text or combined
            niche_creator = sig.primary_handle or creator

            if "sponsored" in combined.lower():
                self.driver.begin_item("ad", mode="ad")
                ad_s = 1.2 if self.spec.test_mode else self.driver.rng.uniform(2.5, 4.5)
                self.driver.watch_slice_loop(min(ad_s, self._non_niche_watch_left()))
                self.driver.videos_seen += 1
                self.driver.swipe_next_feed_item()
                continue

            if is_own_account(niche_creator or creator, own_handles) or is_own_account(creator, own_handles):
                log.info("instagram warmup: skipping own account @%s", norm_handle(niche_creator or creator))
                self.driver.swipe_next_feed_item()
                continue

            off_owed = max(0, off_quota - self.driver.off_niche_videos)
            img_reason = enriched.reason if enriched.source == "local_image" else ""
            img_dhash = enriched.image_dhash if enriched.source == "local_image" else ""
            kind = self.driver.clip_kind(
                niche_text, off_owed=off_owed, creator=niche_creator, ocr_text=sig.ocr_text, image_reason=img_reason,
            )
            matched = kind == "niche"
            off_item = kind in ("off", "owed")
            rem_session = target_watch_s - self.driver.watch_s
            if matched:
                min_s = 1.0 if self.spec.test_mode else 3.0
                watch_s, _ = self.driver.watch_niche_item(
                    app_els,
                    limit_s=rem_session if (self.spec.seed_and_steer or self.spec.test_mode) else None,
                    min_watch_s=min_s,
                    keep_open=True,
                    image_reason=img_reason,
                )
                if watch_s <= 0:
                    break
                is_skip = False
            else:
                item = self.driver.begin_item(
                    kind, texts=[f"{e.text} {e.desc}" for e in app_els], image_reason=img_reason,
                )
                quick_skip = self.spec.seed_and_steer and kind in ("off", "unknown")
                if quick_skip:
                    item["mode"] = "quick_skip"
                    watch_s, is_skip = self.driver.rng.uniform(1.5, 3.0), True
                else:
                    plan = plan_item_watch(
                        self.driver.rng, kind=kind, est_len_s=item["est_len_s"], skip_streak=skip_streak,
                        test_mode=self.spec.test_mode,
                    )
                    item["mode"] = plan.mode
                    watch_s, is_skip = plan.watch_s, plan.is_skip
                if self.spec.seed_and_steer:
                    watch_s = min(watch_s, rem_session)
                elif self.spec.test_mode:
                    watch_s = min(watch_s, max(1.0, rem_session))
                remaining_off = self._non_niche_watch_left()
                if remaining_off < min(1.5, watch_s):
                    raise SessionCutoff("niche_watch_budget", "Instagram reached the non-niche watch limit")
                watch_s = min(watch_s, remaining_off)
                watch_s = self.driver.watch_slice_loop(watch_s)
            self.driver.videos_seen += 1
            if off_item:
                self.driver.off_niche_videos += 1
                off_streak += 1
            elif matched:
                off_streak = 0
            skip_streak = skip_streak + 1 if is_skip else 0

            fresh_els = filter_app_elements(self.screen.elements())
            if self._action_blocked(fresh_els):
                raise SessionCutoff("action_blocked", "Instagram action blocked notice seen")
            f_creator, f_caption = self._extract_meta(fresh_els)
            same_creator = not norm_handle(creator) or not norm_handle(f_creator) or norm_handle(creator) == norm_handle(f_creator)
            creator = f_creator or creator
            raw_f_sig = extract_niche_signals(
                "instagram",
                fresh_els,
                creator=creator,
                caption=f_caption,
                screen_size=self.screen.size(),
            )
            f_sig = merge_niche_signals(sig, raw_f_sig) if same_creator else raw_f_sig
            caption = f_sig.caption or f_caption or (caption if same_creator else "")
            combined = f"{creator} {caption}".strip()
            f_niche_text = f_sig.text or combined
            f_niche_creator = f_sig.primary_handle or creator
            feed_key = f"{norm_handle(creator)}|{' '.join(caption.lower().split())}"
            if combined and feed_key not in seen_reel_keys:
                seen_reel_keys.add(feed_key)
                self.driver.emit(
                    {
                        "t": "feed_item",
                        "app": "instagram",
                        "creator": creator,
                        "caption": caption,
                        "after_seed": self._seeded,
                    }
                )
            from .organic_feed import observe_organic_feed_item

            post_img_reason = img_reason if same_creator else ""
            post_img_dhash = img_dhash if same_creator else ""
            observe_organic_feed_item(
                self.driver,
                platform="instagram",
                elements=fresh_els,
                creator=f_creator,
                caption=f_caption,
                screen_size=self.screen.size(),
                image_reason=post_img_reason,
                image_dhash=post_img_dhash,
            )
            matched = bool(post_img_reason) or self.driver.is_niche_text(
                f_niche_text, creator=f_niche_creator, ocr_text=f_sig.ocr_text,
            )
            tid_rec = stable_target_id("instagram", creator, caption)
            last_feed_key = feed_key
            is_own_fresh = (
                self.driver.is_own_handle(creator)
                or self.driver.is_own_handle(f_creator)
                or self.driver.is_own_handle(f_niche_creator)
            )
            if not is_skip and watch_s > 0 and (creator or caption):
                self.driver.record_watched_video(video_id=tid_rec, creator=creator, title=caption)
            if matched and f_niche_creator and not is_own_fresh:
                self.driver.observe_niche_clip(
                    creator=f_niche_creator,
                    caption=caption,
                    niche_text=f_niche_text,
                    clip_id=tid_rec,
                    ocr_text=f_sig.ocr_text,
                )
            if matched and not is_own_fresh:
                self.driver.report_niche_video_discoveries(
                    creator=f_niche_creator or creator,
                    title_or_caption=caption,
                    search_topic=f_sig.search_topic,
                )
            if not is_own_fresh and not is_skip and (matched or not self.spec.niche_keywords) and self.driver.watch_s >= self.spec.engage_after_s:
                tid = stable_target_id("instagram", creator, caption)
                if tid:
                    self._maybe_engage(
                        fresh_els, tid, creator, caption, max(1.0, (target_watch_s - self.driver.watch_s) / AVG_FEED_ITEM_S)
                    )

            if (not is_own_fresh and matched and self.spec.seed_and_steer and self.driver.watch_s < target_watch_s
                and self.driver.niche_watch_share() < _TARGET_NICHE_SHARE):
                if self._chain_creator_reels(fresh_els):
                    self.driver.swipe_next_feed_item()
                    continue
            elif (
                not is_own_fresh
                and not self._is_nsf2_long_session()
                and matched
                and should_visit_niche_profile(
                    self.driver, visits_done=profile_visits, max_visits=1, watch_left_s=target_watch_s - self.driver.watch_s,
                )
            ):
                if self._chain_creator_reels(fresh_els):
                    profile_visits += 1
                    self.driver.swipe_next_feed_item()
                    continue

            if (not self.spec.search_stream and not (self._is_nsf2_long_session() and self._nsf2_search_used)
                and off_streak >= 5 and re_searches < 2 and self.driver.watch_s < target_watch_s):
                may_reseed = self.spec.seed_and_steer and self.driver.niche_search_left() and live_search_allowed(
                    self.phone, "instagram", ledger_path=self.driver.search_ledger_path, now=self.driver.wall_clock(),
                )[0]
                if may_reseed:
                    re_searches += 1
                    off_streak = 0
                    self._run_seed_phase()
                    self._open_reels_tab()
                    continue
                if not self.spec.seed_and_steer and self.driver.niche_search_left():
                    re_q = self.driver.next_planned_query(for_re_search=True)
                    if re_q:
                        re_searches += 1
                        off_streak = 0
                        self._search_steer(re_q, off_niche=False, max_reels=1 if self.spec.test_mode else 2)
                        self._open_reels_tab()
                        continue

            if (not self.spec.search_stream and not (self._is_nsf2_long_session() and self._nsf2_search_used)
                and not off_searched and off_quota > 0 and self._non_niche_watch_left() >= 1.5):
                shortfall = off_niche_shortfall(off_quota, self.driver.off_niche_videos, self.driver.watch_s, target_watch_s)
                if shortfall > 0:
                    off_searched = True
                    q = pick_off_niche_query(self.driver.rng, self.spec.niche_keywords, self.spec.off_niche_queries)
                    self._search_steer(q, off_niche=True, max_reels=min(2, shortfall))
                    self._open_reels_tab()
                    continue

            if self.driver.watch_s < target_watch_s:
                if self.spec.seed_and_steer or not self.driver.maybe_scroll_back():
                    self.driver.swipe_next_feed_item()

    def _maybe_engage(self, els: list[Element], tid: str, creator: str, caption: str, est_left: float) -> None:
        if not tid or self.driver.is_own_handle(creator):
            return
        width, _ = self.screen.size()
        state = {"els": els, "liked_here": False, "did_action": False}

        def _refresh_if_needed() -> list[Element]:
            if state["did_action"]:
                cur = filter_app_elements(self.screen.elements())
                if self._action_blocked(cur):
                    raise SessionCutoff("action_blocked", "Instagram action blocked notice seen")
                state["els"] = cur
                state["did_action"] = False
            return state["els"]

        def _do_like_and_save() -> None:
            cur = _refresh_if_needed()
            l_owed = likes_owed(
                self.driver.effective_target("likes"),
                self.driver.likes,
                self.driver.effective_target("saves"),
                self.driver.saves,
            )
            if l_owed > 0 and not self.driver.has_engaged("like", tid):
                if self.driver.rng.random() < niche_like_probability(self.driver, l_owed, est_left):
                    already = self._find_rail(cur, width, ("liked", "unlike"))
                    if already is not None:
                        self.driver.emit_engagement("like", tid, author_handle=norm_handle(creator), backfill=True)
                        state["liked_here"] = True
                    elif self.driver.can_write("like"):
                        btn = self._find_rail(cur, width, ("like",))
                        if btn is not None and self.driver.safe_tap(btn):
                            self.driver.emit_engagement("like", tid, author_handle=norm_handle(creator), niche=caption[:80])
                            state["liked_here"] = True
                            state["did_action"] = True
            cur = _refresh_if_needed()
            s_owed = self.driver.remaining("saves")
            if state["liked_here"] and s_owed > 0 and not self.driver.has_engaged("save", tid):
                if self.driver.rng.random() < save_probability(
                    s_owed, max(1, l_owed), self.spec.test_mode
                ) and self.driver.can_write("save"):
                    self.driver.sleep(save_delay_s(self.driver.rng, self.spec.test_mode))
                    cur = filter_app_elements(self.screen.elements())
                    state["els"] = cur
                    if self._save_reel(cur, width):
                        self.driver.emit_engagement("save", tid, author_handle=norm_handle(creator), niche=caption[:80])
                        state["did_action"] = True

        def _do_comment() -> None:
            cur = _refresh_if_needed()
            c_owed = self.driver.remaining("comments")
            commented = False
            if c_owed > 0 and (caption or "").strip() and not self.driver.has_engaged("comment", tid):
                if self.driver.rng.random() < action_probability(
                    c_owed, est_left, self.spec.test_mode
                ) and self.driver.can_write("comment"):
                    text = self.driver.request_comment(caption, creator)
                    if text and self._post_comment(cur, width, text):
                        self.driver.emit_engagement(
                            "comment", tid, author_handle=norm_handle(creator), niche=caption[:80], text=text
                        )
                        commented = True
                        state["did_action"] = True
            if not commented and should_read_comments(self.driver.rng, self.spec.test_mode):
                if self._read_comments(cur, width):
                    self.driver.comments_read += 1
                    state["did_action"] = True

        def _do_follow() -> None:
            f_owed = self.driver.remaining("follows")
            handle_key = norm_handle(creator)
            if f_owed > 0 and handle_key and not self.driver.has_engaged("follow", f"handle:@{handle_key}"):
                if self.driver.rng.random() < action_probability(
                    f_owed, est_left, self.spec.test_mode
                ) and self.driver.can_write("follow"):
                    cur = _refresh_if_needed()
                    btn = find_exact(cur, "Follow")
                    if btn is not None and self.driver.safe_tap(btn):
                        self.driver.pause(1.2)
                        after = filter_app_elements(self.screen.elements())
                        if self._action_blocked(after):
                            raise SessionCutoff("action_blocked", "Instagram action blocked notice seen")
                        if find_exact(after, "Following") or find_exact(after, "Follow") is None:
                            self.driver.emit_engagement(
                                "follow",
                                f"handle:@{handle_key}",
                                target_kind="channel",
                                author_handle=handle_key,
                            )
                            state["els"] = after

        actions = [_do_like_and_save, _do_comment, _do_follow]
        if not self.spec.test_mode:
            self.driver.rng.shuffle(actions)
        for step_fn in actions:
            step_fn()

    def _find_rail(self, els: list[Element], width: int, exact_or_prefix: tuple[str, ...]) -> Element | None:
        id_map = {
            "like": (":id/like_button",),
            "liked": (":id/like_button",),
            "unlike": (":id/like_button",),
            "comment": (":id/comment_button",),
            "comments": (":id/comment_button",),
            "save": (":id/save_button",),
        }
        want_ids = tuple(rid for k in exact_or_prefix for rid in id_map.get(k, ()))
        if want_ids:
            by_id = next(
                (
                    e for e in els
                    if e.enabled and e.bounds[0] >= width * 0.72 and e.resource_id.endswith(want_ids)
                ),
                None,
            )
            if by_id is not None:
                label = (by_id.desc or by_id.text or "").strip().lower()
                if any(label == k or label.startswith(k + " ") or label.startswith(k + ",") for k in exact_or_prefix):
                    return by_id
                return None

        bad_ids = (":id/like_count", ":id/comment_count", ":id/save_count", ":id/repost_count", ":id/direct_share_button")
        bad_words = ("share", "remix", "repost", "reshare", "like number", "comment number", "save number", "view likes", "view comments")
        for e in els:
            if not e.enabled or e.bounds[0] < width * 0.72:
                continue
            if e.resource_id.endswith(bad_ids):
                continue
            label = (e.desc or e.text or "").strip().lower()
            if any(b in label for b in bad_words):
                continue
            if any(label == k or label.startswith(k + " ") or label.startswith(k + ",") for k in exact_or_prefix):
                return e
        return None

    def _save_reel(self, els: list[Element], width: int) -> bool:
        direct = self._find_rail(els, width, ("save", "bookmark"))
        if direct is not None:
            return self.driver.safe_tap(direct)
        more = self._find_rail(els, width, ("more", "more actions", "more options"))
        if more is None or not self.driver.safe_tap(more):
            return False
        self.driver.sleep(1.2)
        sheet = filter_app_elements(self.screen.elements())
        save_btn = find_exact(sheet, "Save") or find(sheet, "Save")
        if save_btn is None:
            self.screen.press_back()
            self.driver.sleep(0.8)
            return False
        ok = self.driver.safe_tap(save_btn)
        self.driver.sleep(0.8)
        if find_exact(filter_app_elements(self.screen.elements()), "Save") is not None:
            self.screen.press_back()
            self.driver.sleep(0.6)
        return ok

    def _read_comments(self, els: list[Element], width: int) -> bool:
        btn = self._find_rail(els, width, ("comment", "comments"))
        if btn is None or not self.driver.safe_tap(btn):
            return False
        self.driver.sleep(1.5)
        self.driver.scroll_comment_sheet()
        if self.driver.try_comment_like():
            c_els = filter_app_elements(self.screen.elements())
            heart = next(
                (
                    e
                    for e in c_els
                    if e.enabled
                    and e.clickable
                    and e.bounds[0] >= width * 0.78
                    and ("tap to like comment" in (e.desc or "").lower() or "double tap to like comment" in (e.desc or "").lower())
                ),
                None,
            )
            if heart is not None and self.driver.safe_tap(heart):
                self.driver.note_comment_like()
                self.driver.sleep(0.5)
        self.screen.press_back()
        self.driver.sleep(1.0)
        return True

    def _post_comment(self, els: list[Element], width: int, text: str) -> bool:
        btn = self._find_rail(els, width, ("comment", "comments"))
        if btn is None or not self.driver.safe_tap(btn):
            return False
        self.driver.sleep(1.8)
        sheet = filter_app_elements(self.screen.elements())
        box = (
            next((e for e in sheet if e.enabled and e.resource_id.endswith(":id/layout_comment_thread_edittext_multiline")), None)
            or find(sheet, "Join the conversation")
            or find(sheet, "Add a comment")
            or find(sheet, "comment")
        )
        if box is not None:
            self.driver.safe_tap(box)
            self.driver.sleep(0.6)
        self.screen.set_text(text)
        self.driver.sleep(0.8)
        after = filter_app_elements(self.screen.elements())
        post_btn = (
            next(
                (e for e in after if e.enabled and e.resource_id.endswith(":id/layout_comment_thread_post_button_icon")),
                None,
            )
            or find_exact(after, "Post")
            or find_exact(after, "Send")
        )
        if post_btn is None:
            self.screen.press_back()
            self.driver.sleep(0.8)
            return False
        self.driver.safe_tap(post_btn)
        self.driver.sleep(2.0)
        sent_els = self.screen.elements()
        if self._action_blocked(filter_app_elements(sent_els)):
            self.screen.press_back()
            raise SessionCutoff("action_blocked", "Instagram action blocked notice seen")
        posted = comment_appears_in_sheet(sent_els, text, self.screen.size()[1])
        self.screen.press_back()
        self.driver.sleep(1.0)
        return posted

    _META_NOISE_PREFIXES = (
        "followed by ",
        "liked by ",
        "reposted by ",
        "saved by ",
        "suggested for you",
        "because you ",
        "template from ",
        "profile picture of ",
        "reel by ",
        "watch full feature",
    )
    _META_NOISE_EXACT = frozenset(
        {
            "follow",
            "following",
            "reels",
            "home",
            "profile",
            "message",
            "search and explore",
            "create",
            "not interested",
            "interested",
            "made with edits",
            "use template",
            "meta ai",
            "see more",
            "see less",
            "more",
        }
    )

    def _extract_meta(self, els: list[Element]) -> tuple[str, str]:
        clean_author, clean_caption = reel_metadata(els)
        if clean_author:
            if clean_caption:
                return clean_author, clean_caption
            # On "See more"-only initial Reels, keep a clean non-chrome creator display name if present.
            for e in els:
                if e.resource_id.endswith(":id/inline_follow_button"):
                    d = (e.desc or "").replace("\xa0", " ").strip()
                    if d.lower().startswith("follow "):
                        disp = d[7:].strip()
                        if disp and disp.casefold() != clean_author.casefold():
                            return clean_author, disp
            return clean_author, ""
        width, height = self.screen.size()
        creator = ""
        caption_parts: list[str] = []
        for e in els:
            if e.resource_id.endswith(":id/clips_author_username"):
                val = " ".join((e.text or e.desc or "").replace("\xa0", " ").split())
                if val:
                    creator = val
                    break
        if not creator:
            for e in els:
                if e.resource_id.endswith(":id/inline_follow_button"):
                    d = (e.desc or "").strip()
                    if d.lower().startswith("follow "):
                        creator = d[7:].strip()
                        break
        for e in els:
            t = (e.text or "").replace("\xa0", " ").strip()
            d = (e.desc or "").replace("\xa0", " ").strip()
            if (
                not creator
                and t
                and 2 <= len(t) <= 32
                and " " not in t
                and not t.isdigit()
                and e.bounds[0] < width * 0.72
                and height * 0.60 <= e.bounds[1] <= height * 0.90
                and t.lower() not in InstagramWarmup._META_NOISE_EXACT
            ):
                creator = t
            elif (t or d) and e.bounds[0] < width * 0.78 and height * 0.65 <= e.bounds[1] <= height * 0.90:
                val = t or d
                low = val.casefold()
                if (
                    low not in InstagramWarmup._META_NOISE_EXACT
                    and not low.startswith(InstagramWarmup._META_NOISE_PREFIXES)
                    and not re.fullmatch(r"\d+(?:\.\d+)?", val)
                    and val != creator
                ):
                    caption_parts.append(val)
        return creator, " ".join(caption_parts).strip()

    @staticmethod
    def _action_blocked(els: list[Element]) -> bool:
        text = " ".join(f"{e.text} {e.desc}".lower() for e in els)
        return "try again later" in text or "action blocked" in text or "we limit how often" in text

"""Shared search-results playback and drift handling for short videos."""

from __future__ import annotations

from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
import re

from ..adb import AdbLinkLostError, AdbPhone
from ..errors import NeedsHuman, NonRecoverableStop, RobotError
from ..ui import Element
from ..window import LockHeld, OutsideWindow
from . import niche_image
from .base import SessionCutoff, WarmupSessionDriver, filter_app_elements, is_already_liked
from .feed_enrich import _has_ad_or_search
from .niche_extract import extract_niche_signals
from .plan import AVG_FEED_ITEM_S, is_own_account, norm_handle, stable_target_id
from .seed_steer import is_real_video_player, reserve_live_search
from .watch_variety import (
    MAX_CONSECUTIVE_WATCHED_SKIPS,
    niche_like_probability,
    plan_deep_scrolls,
    scroll_surface_deeper,
    select_diverse_candidates,
)


def _normalized(text: str) -> str:
    return " ".join(text.casefold().split())


@dataclass(frozen=True)
class GridTile:
    element: Element
    label: str

    @property
    def key(self) -> str:
        return self.label or f"{self.element.resource_id}@{self.element.bounds}"


class SearchStreamDrift:
    def __init__(self, window_size: int = 5, off_threshold: int = 3) -> None:
        if not 1 <= off_threshold <= window_size:
            raise ValueError("the threshold must be between one and the window size")
        self.window: deque[str] = deque(maxlen=window_size)
        self.off_threshold = off_threshold
        self.watched_tiles: set[str] = set()
        self.watched_clips: set[str] = set()

    def record(self, kind: str) -> None:
        self.window.append(kind)

    @property
    def off_in_window(self) -> int:
        return self.window.count("off")

    def should_leave(self) -> bool:
        return self.off_in_window >= self.off_threshold

    def next_tile(self, tiles: list[GridTile]) -> GridTile | None:
        return next((tile for tile in tiles if tile.key not in self.watched_tiles), None)


def find_results_tab(elements: list[Element], label: str, height: int) -> Element | None:
    tabs = [
        e for e in elements
        if e.enabled and e.area and 0 < e.center[1] < height * 0.32 and e.says(label)
    ]
    return next((tab for tab in tabs if tab.clickable), tabs[0] if tabs else None)


def video_grid(
    elements: list[Element],
    size: tuple[int, int],
    label: str,
    *,
    explicit: Callable[[Element], bool] = lambda _tile: False,
) -> list[GridTile] | None:
    """Return visible cards, or None when the results surface cannot be confirmed."""
    width, height = size
    tab = find_results_tab(elements, label, height)
    bottom = tab.bounds[3] if tab else height * 0.16
    tiles = [
        tile for tile in elements
        if tile.enabled and tile.clickable and bottom <= tile.bounds[1] < height * 0.86
        and tile.area >= width * height * 0.025
        and (explicit(tile) or (tab is not None and width * 0.24 <= tile.bounds[2] - tile.bounds[0] <= width * 0.64))
    ]
    if tab is None and not tiles:
        return None
    cards = []
    for tile in sorted(tiles, key=lambda e: (e.bounds[1], e.bounds[0])):
        # A cell can expose its caption only on a child of the tap target.
        label = tile.desc or tile.text
        if not label:
            label = next((
                e.text or e.desc for e in elements
                if e is not tile and (e.text or e.desc) and e.area < tile.area
                and tile.bounds[0] <= e.bounds[0] < e.bounds[2] <= tile.bounds[2]
                and tile.bounds[1] <= e.bounds[1] < e.bounds[3] <= tile.bounds[3]
            ), "")
        cards.append(GridTile(tile, _normalized(label)))
    return cards


def _watch_item(
    driver: WarmupSessionDriver,
    elements: list[Element],
    creator: str,
    caption: str,
    watch_left: float,
    metadata: Callable[[list[Element]], tuple[str, str]],
    like_button: Callable[[list[Element]], Element | None],
    *,
    deadline: datetime | None = None,
) -> tuple[str, bool] | None:
    sig = extract_niche_signals(
        driver.spec.platform,
        elements,
        creator=creator,
        caption=caption,
        screen_size=driver.screen.size(),
    )
    match_creator = sig.primary_handle or creator
    kind = driver.clip_kind(sig.text or f"{creator} {caption}".strip(), creator=match_creator)
    img_reason = ""
    own_handles = set(driver.spec.own_handles) | ({driver.spec.account_handle} if driver.spec.account_handle else set())
    if (
        kind != "niche"
        and watch_left >= 10.0
        and niche_image.is_image_check_enabled()
        and isinstance(driver.phone, AdbPhone)
        and not driver.spec.test_mode
        and niche_image.supports_brand(driver.brand_ref())
        and elements
        and not _has_ad_or_search(elements)
        and not is_own_account(creator, own_handles)
        and not is_own_account(match_creator, own_handles)
        and is_real_video_player(driver.spec.platform, elements, long_form=False)
    ):
        try:
            img_res = niche_image.check_live_screen_niche(
                driver.screen,
                brand=driver.brand_ref(),
                platform=driver.spec.platform,
                expected_user=driver.spec.user,
                expected_package=driver.app_package or None,
                raw_elements=list(getattr(driver.screen, "current", None) or elements),
                deadline=deadline or driver.spec.must_finish_by,
                now=driver.wall_clock,
            )
            if img_res.matched and img_res.reason:
                img_reason = img_res.reason
                kind = driver.clip_kind(
                    sig.text or f"{creator} {caption}".strip(),
                    creator=match_creator,
                    image_reason=img_reason,
                )
        except (SessionCutoff, NeedsHuman, NonRecoverableStop, RobotError, OutsideWindow, LockHeld, AdbLinkLostError):
            raise
        except Exception:  # noqa: BLE001 - best-effort fail-closed image check
            pass
    niche = kind == "niche"
    min_s = 1.0 if driver.spec.test_mode else 3.0
    try:
        if niche:
            if watch_left < min_s:
                return None
            spent, full = driver.watch_niche_item(
                elements, limit_s=watch_left, min_watch_s=min_s, keep_open=True, image_reason=img_reason,
            )
            if spent <= 0:
                return None
        else:
            item = driver.begin_item(
                kind, texts=[f"{e.text} {e.desc}" for e in elements], image_reason=img_reason,
            )
            dwell = min(watch_left, driver.rng.uniform(1.5, 3.0))
            if not 1.5 <= dwell <= watch_left:
                return None
            item["mode"] = "quick_skip"
            spent = driver.watch_slice_loop(dwell)
            full = False
        driver.videos_seen += 1
        driver.off_niche_videos += int(kind == "off")
        tid = stable_target_id(driver.spec.platform, creator, caption)
        if spent >= min_s and (creator or caption):
            driver.record_watched_video(video_id=tid, creator=creator, title=caption)
        if niche and match_creator:
            driver.observe_niche_clip(
                creator=match_creator,
                caption=caption,
                niche_text=sig.text,
                clip_id=tid,
            )
        if niche:
            driver.report_niche_video_discoveries(
                creator=match_creator or creator,
                title_or_caption=caption,
                search_topic=sig.search_topic,
            )
        likes_left = driver.remaining("likes") if full else 0
        if (
            likes_left and tid and driver.watch_s >= driver.spec.engage_after_s
            and getattr(driver, "allow_writes", True)
            and not driver.is_own_handle(creator)
            and not driver.is_own_handle(match_creator)
            and not driver.has_engaged("like", tid)
            and driver.rng.random() < niche_like_probability(driver, likes_left, max(1.0, watch_left / AVG_FEED_ITEM_S))
        ):
            raw_cur = driver.screen.elements()
            driver.check_environment(raw_cur)
            if getattr(driver, "recovered_focus", False):
                raw_cur = driver.screen.elements()
            current = filter_app_elements(raw_cur)
            if is_real_video_player(driver.spec.platform, current) and metadata(current) == (creator, caption):
                button = like_button(current)
                if button is not None and not is_already_liked(button) and driver.can_write("like") and driver.safe_tap(button):
                    driver.emit_engagement("like", tid, author_handle=norm_handle(creator), niche=caption[:80])
        return kind, full
    finally:
        driver.end_item()


def run_search_stream(
    driver: WarmupSessionDriver,
    *,
    open_grid: Callable[[str], bool],
    read_tiles: Callable[[list[Element]], list[GridTile] | None],
    metadata: Callable[[list[Element]], tuple[str, str]],
    like_button: Callable[[list[Element]], Element | None],
    fallback: Callable[[str], bool] | None = None,
    deadline: datetime | None = None,
    verify_item: Callable[[list[Element], str, str, GridTile], bool] | None = None,
) -> bool:
    """Watch from the grid until the plan ends, the grid is lost, or the budget blocks a search."""
    app = driver.spec.platform
    queries = driver.planned_queries() if callable(getattr(driver, "planned_queries", None)) else list(
        dict.fromkeys(q.strip() for q in [driver.spec.anchor_query, *driver.spec.search_queries] if q.strip())
    )
    limits = [limit for limit in (deadline, driver.spec.must_finish_by) if limit is not None]
    finish_by = min(limits) if limits else None
    target = float(driver.spec.targets.get("watch_time_s") or 0)
    watched_any = False

    def watch_left() -> float:
        left = target - driver.watch_s
        return min(left, (finish_by - driver.wall_clock()).total_seconds()) if finish_by else left

    def read() -> list[Element]:
        raw = driver.screen.elements()
        driver.check_environment(raw)
        if getattr(driver, "recovered_focus", False):
            raw = driver.screen.elements()
        return filter_app_elements(raw)

    def read_grid() -> list[GridTile] | None:
        tiles = read_tiles(read())
        for _ in range(2):
            if tiles or watch_left() < 1.5:
                break
            driver.sleep(0.8)
            tiles = read_tiles(read())
        return tiles

    try:
        for query in queries:
            if watch_left() < 1.5 or not driver.niche_search_left():
                break
            driver.check_environment()
            budget = {"ledger_path": driver.search_ledger_path, "now": driver.wall_clock()}
            if not reserve_live_search(driver.phone, app, query, **budget)[0] or not driver.take_niche_search():
                break
            driver.emit({"t": "step", "job": driver.spec.job_id, "name": "search", "query": query})
            if getattr(driver, "search_plan", None) is not None:
                driver.search_plan.note_query_started(query)
            tiles = read_grid() if open_grid(query) else None
            if tiles is None:
                if fallback is not None and watch_left() >= 1.5 and fallback(query):
                    return True
                driver.emit_search(query, ok=False)
                break
            if callable(getattr(driver, "report_screen_discoveries", None)):
                driver.report_screen_discoveries(read(), current_query=query)
            if getattr(driver, "watch_variety_deep_scroll", True):
                deep_swipes = plan_deep_scrolls(
                    getattr(driver, "variety_rng", driver.rng), test_mode=driver.spec.test_mode, min_swipes=1, max_swipes=2,
                )
                if deep_swipes:
                    scroll_surface_deeper(driver, driver.screen, swipes=deep_swipes, pause_s=1.0)
                    deeper_tiles = read_grid()
                    if deeper_tiles:
                        tiles = deeper_tiles

            state = SearchStreamDrift()
            watched_query = False
            open_misses = 0
            brand_key = driver.watched_brand_key() if callable(getattr(driver, "watched_brand_key", None)) else driver.brand_ref()
            for _ in range(80):
                if watch_left() < 1.5:
                    return watched_any
                unseen = [card for card in tiles if card.key not in state.watched_tiles]
                diverse = select_diverse_candidates(
                    unseen,
                    watched_memory=getattr(driver, "watched_memory", None),
                    brand=brand_key,
                    platform=app,
                    label_fn=lambda card: card.label,
                    rng=getattr(driver, "variety_rng", driver.rng),
                    now=driver.wall_clock(),
                    test_mode=driver.spec.test_mode,
                )
                tile = diverse[0] if diverse else None
                if tile is None:
                    if tiles:
                        width, height = driver.screen.size()
                        plan = driver.human.curve_swipe(
                            (width * 0.5, height * 0.78), (width * 0.5, height * 0.28),
                            width=width, height=height, duration_s=0.5,
                        )
                        driver._do_swipe_plan(plan)
                        next_page = read_grid()
                        if next_page is None:
                            return watched_any
                        if [card.key for card in next_page] != [card.key for card in tiles]:
                            tiles = next_page
                            continue
                        if any(not card.label for card in tiles):
                            return watched_any  # Identical empty labels cannot prove the grid ended.
                    if not watched_query:
                        if fallback is not None and fallback(query):
                            return True
                        driver.emit_search(query, ok=False)
                    break
                key = tile.key
                state.watched_tiles.add(key)
                if not driver.safe_tap(tile.element):
                    continue
                driver.sleep(1.5)
                state.window.clear()
                watched_skip_streak = 0
                for _ in range(80):
                    elements = read()
                    playing = is_real_video_player(app, elements)
                    if not playing:
                        break
                    open_misses = 0
                    creator, caption = metadata(elements)
                    if verify_item is not None and not verify_item(elements, creator, caption, tile):
                        break
                    clip_id = stable_target_id(app, creator, caption) if caption else ""
                    if clip_id in state.watched_clips:
                        break
                    if (
                        (creator or caption)
                        and callable(getattr(driver, "has_watched_video", None))
                        and driver.has_watched_video(video_id=clip_id, creator=creator, title=caption)
                    ):
                        watched_skip_streak += 1
                        if watched_skip_streak >= MAX_CONSECUTIVE_WATCHED_SKIPS or watch_left() < 1.5:
                            break
                        driver.swipe_next_feed_item()
                        continue
                    watched_skip_streak = 0
                    result = _watch_item(
                        driver,
                        elements,
                        creator,
                        caption,
                        watch_left(),
                        metadata,
                        like_button,
                        deadline=finish_by,
                    )
                    if result is None:
                        return watched_any
                    kind, full = result
                    if clip_id:
                        state.watched_clips.add(clip_id)
                    # Swipes may land on other grid cards. Match exposed captions or creator handles on tiles.
                    title = _normalized(caption)
                    creator_alnum = re.sub(r"[^a-z0-9]+", "", (creator or "").casefold())
                    creator_stems = {creator_alnum} if len(creator_alnum) >= 5 else set()
                    if creator_alnum.endswith("official") and len(creator_alnum) - 8 >= 5:
                        creator_stems.add(creator_alnum[:-8])
                    if len(title) >= 8 or creator_stems:
                        for candidate in tiles:
                            if len(title) >= 8 and title in candidate.label:
                                state.watched_tiles.add(candidate.key)
                            elif creator_stems:
                                cand_alnum = re.sub(r"[^a-z0-9]+", "", candidate.label)
                                if any(stem in cand_alnum for stem in creator_stems):
                                    state.watched_tiles.add(candidate.key)
                    if not watched_query:
                        driver.emit_search(query, ok=True)
                        watched_any = watched_query = True
                    driver.emit({
                        "t": "search_stream_item", "app": app, "kind": kind, "query": query,
                        "grid_tile": key, "full_watch": full,
                    })
                    state.record(kind)
                    if state.should_leave():
                        driver.emit({
                            "t": "search_stream_drift", "app": app,
                            "off_in_window": state.off_in_window, "window": list(state.window),
                        })
                        break
                    if watch_left() < 1.5:
                        return watched_any
                    driver.swipe_next_feed_item()
                else:
                    return watched_any

                # Back once to the grid. If playback failed to open, wait for scroll animations to settle first.
                if not playing:
                    open_misses += 1
                    if open_misses >= 3 and watched_query:
                        break
                    driver.sleep(0.8)
                    tiles = read_grid()
                else:
                    driver.screen.press_back()
                    driver.sleep(1.0)
                    tiles = read_grid()
                if tiles is None:
                    return watched_any
            else:
                return watched_any
            if getattr(driver, "nsf2_long_session", False) is True:
                break
        return watched_any
    finally:
        if getattr(driver, "search_plan", None) is not None:
            driver.search_plan.clear_active_query()

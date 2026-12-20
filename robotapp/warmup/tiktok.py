"""Native Android TikTok warmup flow (musically / trill) reusing Humanizer."""

from __future__ import annotations

import inspect
import logging
import re
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from ..account_guard import preflight_warmup_account, verify_warmup_account
from ..adb import AdbLinkLostError, AdbPhone
from ..errors import AbortPost, NeedsHuman, NonRecoverableStop
from ..journal import Journal
from ..post.tiktok import HOME, PLAY_PACKAGE, PROFILE, TikTokPoster, _dismiss_control, _says_play_sheet, check_handle, tiktok_package
from ..ui import Element, ScreenTimeout, find, find_exact
from ..window import LockHeld, OutsideWindow
from .base import (
    SessionCutoff,
    WarmupResult,
    WarmupSessionDriver,
    _is_fatal_stop,
    comment_appears_in_sheet,
    filter_app_elements,
    is_already_liked,
    load_liked_hints,
)
from .creators import is_niche, platform_seed_allowlist
from .feed_enrich import enrich_feed_niche
from .niche_extract import extract_niche_signals, merge_niche_signals
from .plan import (
    AVG_FEED_ITEM_S,
    action_probability,
    evaluate_fyp_niche_ratio,
    evaluate_like_stick,
    is_own_account,
    likes_owed,
    niche_match,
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
from .profile_setup import setup_tiktok_profile
from .search_stream import GridTile, find_results_tab, run_search_stream, video_grid
from .seed_steer import (
    MAX_SEED_PHASE_S,
    NSF2_LONG_SESSION_TARGET_VERIFIED,
    Nsf2VerifiedLoopState,
    SeedTarget,
    find_profile_follow_button,
    find_with_ocr_fallback,
    handles_equal,
    is_real_video_player,
    live_search_allowed,
    norm_handle_strict,
    nsf2_verified_watch_count,
    recent_seeded_handles,
    record_seeded_handle,
    reserve_live_search,
    run_seed_phase,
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

_MAX_ITERS = 80


class TikTokWarmup:
    """Native TikTok warmup: handle verify -> search steer -> For You watch & light engagement."""

    def __init__(self, driver: WarmupSessionDriver, journal: Journal | None = None) -> None:
        self.driver = driver
        self._seed_attempted: set[str] = set()
        self._chained_creators: set[str] = set()
        self._verified_display_names: dict[str, str] = {}
        self._seeded = False
        self._long_session_search_used = False
        self.spec = driver.spec
        self.phone = driver.phone
        self.screen = driver.screen
        self.package = self.spec.tiktok_package or tiktok_package(self.spec.user)
        self.poster = TikTokPoster(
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
            self.driver.emit({"t": "step", "job": spec.job_id, "name": "open app", "platform": "tiktok"})
            self.poster._open()
            self._dismiss_play_sheet()
            self.driver.check_environment(self.screen.elements())

            self.driver.emit({"t": "step", "job": spec.job_id, "name": "check handle", "platform": "tiktok"})
            verify_warmup_account(self, return_to_feed=True)

            if "like_stick_check" in (spec.gates or ()):
                self._check_like_stick()

            if (spec.profile_setup or {}).get("enabled") and not self.driver.recovery_writes_blocked():
                pre_s = 5.0 if spec.test_mode else self.driver.rng.uniform(20.0, 40.0)
                total_w = float(spec.targets.get("watch_time_s") or 0)
                if total_w > 0:
                    pre_els = filter_app_elements(self.screen.elements())
                    p_author, p_cap = self._extract_meta(pre_els)
                    p_sig = extract_niche_signals(
                        "tiktok", pre_els, creator=p_author, caption=p_cap, screen_size=self.screen.size(),
                    )
                    p_kind = self.driver.clip_kind(p_sig.text or f"{p_author} {p_cap}".strip(), creator=p_author or p_sig.primary_handle)
                    if p_kind == "niche":
                        self.driver.begin_item("niche", texts=[f"{e.text} {e.desc}" for e in pre_els])
                        self.driver.watch_slice_loop(min(pre_s, total_w))
                        self.driver.end_item()
                    else:
                        cap_pre = min(pre_s, max(3.0, total_w * 0.05)) if spec.seed_and_steer else pre_s
                        self.driver.begin_item(p_kind, mode="quick_skip" if spec.seed_and_steer else "watch")
                        self.driver.watch_slice_loop(min(cap_pre, total_w))
                        self.driver.end_item()
                    self.driver.videos_seen += 1
                setup_tiktok_profile(self.driver, self.poster)
                self._return_to_foryou()

            has_plan_queries = (
                self.driver.search_plan.plan.source in ("bridge", "brand_file")
                and bool(self.driver.planned_queries(limit=1))
            )
            did_search = bool(spec.search_stream or spec.seed_and_steer or has_plan_queries or spec.anchor_query or spec.search_queries)
            if spec.search_stream:
                self._run_search_stream()
                if self.driver.watch_s < float(spec.targets.get("watch_time_s") or 0):
                    self._return_to_foryou()
            elif spec.seed_and_steer:
                self._run_seed_phase()
            elif has_plan_queries or spec.anchor_query or spec.search_queries:
                query = self.driver.next_planned_query() or (spec.anchor_query or "").strip()
                if query:
                    self._search_steer(query, off_niche=False)

            if did_search and self.driver.watch_s < float(spec.targets.get("watch_time_s") or 0):
                from .first_post import refresh_feed_tab

                refresh_feed_tab(self)
            self._feed_loop()
            return self.driver.build_result("done")
        except SessionCutoff as stop:
            log.info("tiktok warmup ended early (%s): %s", stop.reason_code, stop)
            return self.driver.build_result("partial", reason=str(stop), reason_code=stop.reason_code)
        except (NeedsHuman, NonRecoverableStop, OutsideWindow, LockHeld, AdbLinkLostError):
            raise
        except Exception as exc:  # noqa: BLE001
            log.warning("tiktok warmup failed: %s", exc)
            self.driver.shot("failed")
            return self.driver.build_result("failed", reason=str(exc))

    def _read_checked_elements(self) -> list[Element]:
        raw = self.screen.elements()
        self.driver.check_environment(raw)
        if getattr(self.driver, "recovered_focus", False):
            raw = self.screen.elements()
        return filter_app_elements(raw)

    def _check_like_stick(self) -> bool:
        """Run TikTok Like-Stick Check (Phase 2.2): verify previous session's likes stuck in Liked tab.

        If prior likes dropped (0 stuck), abort immediately with `NonRecoverableStop(kind="action_blocked")`
        and recommend a 24-48h pause instead of burning Post #1 on a soft-blocked account.
        """
        hints = load_liked_hints(self.spec.profile_id, "tiktok", path=self.spec.like_stick_path)
        if not hints:
            self.driver.like_stick_ok = True
            self.driver.emit({"t": "gate", "name": "like_stick_check", "ok": True, "checked": 0, "stuck": 0})
            return True

        self.driver.emit({"t": "step", "job": self.spec.job_id, "name": "like_stick_check", "hints": len(hints)})
        liked_texts: list[str] = []
        entered_liked_tab = False
        width, height = self.screen.size()
        try:
            on_profile = False
            for _ in range(3):
                self._dismiss_overlays()
                cur_els = filter_app_elements(self.screen.elements())
                if any(
                    e.resource_id.endswith(":id/ta5")
                    or any(k in f"{e.text} {e.desc}".lower() for k in ("liked videos", "likes tab"))
                    for e in cur_els
                ):
                    on_profile = True
                    break
                if self.poster._tap_nav("Profile"):
                    self.driver.sleep(1.8)
                    self._dismiss_play_sheet()
                    on_profile = True
                    break
                self.driver.sleep(1.0)
            if on_profile:
                def _find_liked_tab(els: list[Element]) -> Element | None:
                    return (
                        next(
                            (
                                e for e in els
                                if e.enabled
                                and any(k in f"{e.text} {e.desc}".lower() for k in ("liked videos", "liked posts", "likes tab", "liked"))
                            ),
                            None,
                        )
                        or find(els, "Liked")
                    )

                def _liked_tab_is_active(els: list[Element]) -> tuple[bool, bool]:
                    texts = [f"{e.text} {e.desc}".strip() for e in els if (e.text or e.desc)]
                    low = " ".join(texts).lower()
                    empty_now = any(m in low for m in ("no liked videos", "videos you like will appear here"))
                    if empty_now:
                        return True, True
                    if any(
                        e.selected
                        and any(k in f"{e.text} {e.desc}".lower() for k in ("liked videos", "liked posts", "likes tab"))
                        for e in els
                    ):
                        return True, False
                    if any(
                        e.resource_id.endswith(":id/nfa") and "liked videos" in (e.text or "").lower()
                        for e in els
                    ):
                        return True, False
                    other_tab_selected = any(
                        e.selected
                        and e.bounds[1] >= int(height * 0.25)
                        and e.bounds[3] <= int(height * 0.60)
                        and any(k in f"{e.text} {e.desc}".lower() for k in ("videos", "posts", "private videos", "favorites", "ai theater"))
                        for e in els
                    )
                    return (not other_tab_selected), False

                p_els = filter_app_elements(self.screen.elements())
                tab_els = p_els
                is_empty_tab = False
                for tap_try in range(3):
                    liked_tab = _find_liked_tab(tab_els)
                    if liked_tab is None or not self.driver.safe_tap(liked_tab):
                        break
                    self.driver.sleep(2.2)
                    tab_els = filter_app_elements(self.screen.elements())
                    active_now, is_empty_tab = _liked_tab_is_active(tab_els)
                    if active_now:
                        entered_liked_tab = True
                        break
                    log.info("tiktok like_stick_check: Liked tab not selected yet after tap %d/3; retrying", tap_try + 1)

                liked_texts = [f"{e.text} {e.desc}".strip() for e in tab_els if (e.text or e.desc)]
                if entered_liked_tab and not is_empty_tab and not evaluate_like_stick(hints, liked_texts).get("ok"):
                    # TikTok's Liked tab renders a 3-column thumbnail grid with view counts only (no creator/caption);
                    # open up to 5 tiles to verify actual liked creator/caption metadata strictly against hints.
                    tiles = self._profile_tiles(tab_els, width, height)
                    if not tiles:
                        self.driver.sleep(1.5)
                        tab_els = filter_app_elements(self.screen.elements())
                        liked_texts.extend(f"{e.text} {e.desc}".strip() for e in tab_els if (e.text or e.desc))
                        tiles = self._profile_tiles(tab_els, width, height)
                    opened_meta: list[tuple[str, str]] = []
                    seen_bounds: set[tuple[int, int, int, int]] = set()
                    for tile in tiles[:5]:
                        if tile.bounds in seen_bounds:
                            continue
                        seen_bounds.add(tile.bounds)
                        if not self.driver.safe_tap(tile):
                            continue
                        self.driver.sleep(2.0)
                        v_els = filter_app_elements(self.screen.elements())
                        creator, caption = self._extract_meta(v_els)
                        if not creator and not caption:
                            # Tile tap may have been swallowed during cold start or player metadata is still loading.
                            still_on_grid = any(
                                e.resource_id.endswith(":id/ta5") or e.says("Liked videos") for e in v_els
                            )
                            if still_on_grid:
                                self.driver.safe_tap(tile)
                            self.driver.sleep(2.0)
                            v_els = filter_app_elements(self.screen.elements())
                            creator, caption = self._extract_meta(v_els)
                        opened_meta.append((creator[:32], caption[:48]))
                        if creator or caption:
                            liked_texts.append(f"{creator} {caption}".strip())
                        for ve in v_els:
                            if ve.text or ve.desc:
                                liked_texts.append(f"{ve.text} {ve.desc}".strip())
                        if not any(e.resource_id.endswith(":id/ta5") or e.says("Liked videos") for e in v_els):
                            self.screen.press_back()
                            self.driver.sleep(1.1)
                        if evaluate_like_stick(hints, liked_texts).get("ok"):
                            break
                    if not evaluate_like_stick(hints, liked_texts).get("ok"):
                        below_sample = [
                            (e.resource_id.rsplit("/", 1)[-1], e.clickable, (e.desc or "")[:28], (e.text or "")[:28], e.bounds)
                            for e in tab_els
                            if e.bounds[1] >= int(height * 0.43) and (e.desc or e.text or e.clickable)
                        ][:10]
                        log.info(
                            "tiktok like_stick_check diag: empty=%s tiles=%d opened=%s below=%s",
                            is_empty_tab, len(tiles), opened_meta, below_sample,
                        )
                        if tiles and opened_meta and not any(c or cap for c, cap in opened_meta):
                            entered_liked_tab = False
                elif entered_liked_tab and is_empty_tab:
                    log.info("tiktok like_stick_check diag: Liked tab explicitly empty; texts=%s", liked_texts[:12])
                if not entered_liked_tab:
                    log.warning(
                        "tiktok like_stick_check: could not select Liked tab on Profile; p_els=%s",
                        [(e.resource_id.rsplit("/", 1)[-1], e.selected, e.desc[:28], e.text[:28]) for e in tab_els if e.desc or e.text][:14],
                    )
            else:
                log.warning("tiktok like_stick_check: could not open Profile tab after 3 attempts")
        finally:
            self._return_to_foryou()

        if not entered_liked_tab:
            verdict = {
                "checked": len(hints),
                "stuck": 0,
                "ok": False,
                "reason": "Like-Stick Check inconclusive: could not open Profile/Liked tab (nav_miss)",
            }
            self.driver.like_stick_ok = False
            self.driver.emit({"t": "gate", "name": "like_stick_check", **verdict})
            return False

        verdict = evaluate_like_stick(hints, liked_texts)
        ok = bool(verdict["ok"])
        self.driver.like_stick_ok = ok
        self.driver.emit({"t": "gate", "name": "like_stick_check", **verdict})
        if not ok:
            why = str(verdict.get("reason") or "Like-Stick Check failed: pause 24-48h (action_blocked)")
            self.driver.emit({
                "t": "needs",
                "kind": "action_blocked",
                "scope": "brand",
                "pause_hours": 36,
                "profile_id": self.spec.profile_id,
                "why": why,
            })
            raise NonRecoverableStop(why, scope="brand", kind="action_blocked")
        return True

    def _dismiss_play_sheet(self) -> None:
        for _ in range(2):
            els = self.screen.elements()
            if _says_play_sheet(els) or self.phone.fore_app()[0] == PLAY_PACKAGE:
                btn = _dismiss_control(els)
                if btn is not None:
                    self.screen.tap(btn)
                else:
                    self.screen.press_back()
                self.driver.sleep(1.2)
                continue
            break

    def _dismiss_overlays(self) -> None:
        self._dismiss_play_sheet()
        labels = ("don't allow", "while using", "not now", "dismiss", "no thanks", "close", "skip")
        for _ in range(2):
            app = filter_app_elements(self.screen.elements())
            btn = next(
                (
                    e
                    for e in app
                    if e.enabled
                    and e.clickable
                    and not (e.resource_id or "").startswith("com.android.systemui:")
                    and any(w in f"{e.text} {e.desc}".lower() for w in labels)
                ),
                None,
            )
            if btn is None:
                break
            self.driver.safe_tap(btn)
            self.driver.sleep(0.8)

    def _find_search_button(self, els: list[Element], width: int, height: int) -> Element | None:
        app = filter_app_elements(els)
        return (
            next(
                (
                    e
                    for e in app
                    if e.enabled
                    and e.bounds[1] < height * 0.25
                    and e.bounds[0] >= width * 0.70
                    and (e.resource_id.endswith((":id/kfv", ":id/kf7", ":id/vpr")) or e.says("Search") or "search" in (e.desc or "").lower())
                ),
                None,
            )
            or next(
                (
                    e
                    for e in app
                    if e.enabled and e.clickable and e.bounds[1] < height * 0.25 and "search" in f"{e.text} {e.desc}".lower()
                ),
                None,
            )
            or next(
                (
                    e
                    for e in app
                    if e.enabled
                    and (e.resource_id.endswith((":id/f3x", ":id/vp6")) or (e.clickable and height * 0.75 <= e.bounds[1] < height * 0.92 and "search" in f"{e.text} {e.desc}".lower()))
                ),
                None,
            )
        )

    def _enter_search_and_submit(self, query: str) -> list[Element] | None:
        width, height = self.screen.size()
        self._dismiss_overlays()
        cur_app = filter_app_elements(self.screen.elements())
        already_in_search = any(
            e.enabled
            and e.bounds[1] < height * 0.25
            and (e.resource_id.endswith((":id/i3_", ":id/i2t", ":id/d39")) or "clear search" in (e.desc or "").lower())
            for e in cur_app
        )
        if not already_in_search:
            search_btn: Element | None = None
            for attempt in range(3):
                self._dismiss_overlays()
                search_btn, _, _ = find_with_ocr_fallback(
                    self.screen,
                    lambda f_els: self._find_search_button(f_els, width, height),
                    filter_fn=filter_app_elements,
                )
                if search_btn is not None:
                    break
                self._return_to_foryou()
                if attempt < 2:
                    self.driver.sleep(0.6)
            if search_btn is None:
                cur_dbg = filter_app_elements(self.screen.elements())
                sample = [
                    (e.resource_id.rsplit("/", 1)[-1], (e.desc or "")[:28], (e.text or "")[:28], e.bounds)
                    for e in cur_dbg
                    if (e.desc or e.text or e.clickable) and (e.bounds[1] < height * 0.25 or e.bounds[1] > height * 0.85)
                ][:12]
                log.info("tiktok warmup: search button not found; skipping search; top_bot=%s", sample)
                self.driver.emit({"t": "search_btn_missing", "app": "tiktok", "query": query})
                return None
            if not self.driver.safe_tap(search_btn):
                return None
            self.driver.sleep(1.8)
            self._dismiss_overlays()

        s_els = filter_app_elements(self.screen.elements())
        clear_btn = next(
            (
                e
                for e in s_els
                if e.enabled
                and e.bounds[1] < height * 0.25
                and (e.resource_id.endswith(":id/d39") or "clear search" in (e.desc or "").lower())
            ),
            None,
        )
        if clear_btn is not None and self.driver.safe_tap(clear_btn):
            self.driver.sleep(0.8)
            s_els = filter_app_elements(self.screen.elements())

        edit_box = next(
            (
                e
                for e in s_els
                if e.enabled
                and e.bounds[1] < height * 0.22
                and (
                    e.resource_id.endswith((":id/i3_", ":id/i2t"))
                    or (e.clickable and e.bounds[0] <= width * 0.35 and e.bounds[2] >= width * 0.45 and "search" not in (e.desc or "").lower())
                )
            ),
            None,
        )
        if edit_box is not None:
            self.driver.safe_tap(edit_box)
            self.driver.sleep(0.5)
        try:
            self.screen.type_text(query, index=0)
        except (TimeoutError, ScreenTimeout, RuntimeError) as exc:
            if _is_fatal_stop(exc):
                raise
            if (
                not hasattr(self.screen, "state")
                and callable(getattr(self.phone, "shell", None))
                and re.fullmatch(r"[A-Za-z0-9._ -]+", query or "")
            ):
                log.warning("tiktok warmup: type_text failed (%s); falling back to adb input text", exc)
                self.phone.shell(f"input text {query.strip().replace(' ', '%s')}", timeout=15)
            else:
                raise
        self.driver.sleep(0.8)

        submit_els = filter_app_elements(self.screen.elements())
        submit_btn = next(
            (
                e
                for e in submit_els
                if e.enabled
                and e.clickable
                and e.bounds[0] >= width * 0.70
                and e.bounds[1] < height * 0.22
                and (e.says("Search") or e.resource_id.endswith(":id/tv_search_textview"))
            ),
            None,
        )
        if submit_btn is not None:
            self.driver.safe_tap(submit_btn)
        else:
            self.driver.submit_search()
        self.driver.pause(2.5)
        self._dismiss_overlays()
        return filter_app_elements(self.screen.elements())

    def _run_search_stream(self, *, deadline: datetime | None = None) -> bool:
        width, height = self.screen.size()

        def read_tiles(elements: list[Element]) -> list[GridTile] | None:
            return video_grid(elements, (width, height), "Videos")

        def open_grid(query: str) -> bool:
            results = self._enter_search_and_submit(query)
            tab = find_results_tab(results or [], "Videos", height)
            if tab is None:
                return False
            for _ in range(2):
                if not self.driver.safe_tap(tab):
                    return False
                self.driver.sleep(2.0)
                cur_els = filter_app_elements(self.screen.elements())
                if video_grid(cur_els, (width, height), "Videos"):
                    return True
                cur_tab = find_results_tab(cur_els, "Videos", height)
                if cur_tab is not None and cur_tab.selected:
                    return True
                if cur_tab is None:
                    return True
                tab = cur_tab
            return True

        return run_search_stream(
            self.driver, open_grid=open_grid, read_tiles=read_tiles, metadata=self._extract_meta,
            like_button=lambda els: self._find_rail_button(els, width, ("like video",)),
            deadline=deadline,
        )

    def _is_long_session(self) -> bool:
        return getattr(self.driver, "nsf2_long_session", False) is True

    def _in_tiktok_app(self) -> bool:
        try:
            fore_pkg, _ = self.phone.fore_app()
        except Exception as exc:  # noqa: BLE001
            if _is_fatal_stop(exc):
                raise
            return False
        if not fore_pkg:
            return getattr(self.phone, "serial", "") == "fake:5555"
        return fore_pkg == self.package

    def _effective_deadline(self, deadline: float) -> float:
        must_finish_by = getattr(self.spec, "must_finish_by", None)
        if must_finish_by is None:
            return deadline
        now_dt = self.driver.wall_clock()
        if now_dt is None:
            return deadline
        tail_s = 2.0 if self.spec.test_mode else 12.0
        hard_left_s = max(0.0, (must_finish_by - now_dt).total_seconds() - tail_s)
        return min(deadline, self.driver.clock() + hard_left_s)

    def _swipe_up_vertical(
        self, *, start_y: float = 0.78, end_y: float = 0.24, duration_s: float = 0.45, pause_s: float = 1.5,
    ) -> None:
        width, height = self.screen.size()
        plan = self.driver.human.curve_swipe(
            (width * 0.5, height * start_y),
            (width * 0.5, height * end_y),
            width=width,
            height=height,
            duration_s=duration_s,
        )
        if hasattr(self.screen, "swipe_curve"):
            self.screen.swipe_curve(plan)
        else:
            x0, y0 = plan.points[0]
            x1, y1 = plan.points[-1]
            self.phone.swipe(x0, y0, x1, y1, int(round(plan.duration_s * 1000)))
        self.driver.sleep(pause_s)

    def _run_seed_phase(self) -> bool:
        if self._is_long_session():
            target_total = 1 if self.spec.test_mode else NSF2_LONG_SESSION_TARGET_VERIFIED
            prior_verified = nsf2_verified_watch_count(self.driver)
            if prior_verified is not None and prior_verified >= target_total:
                self._seeded = True
                self.driver.emit({
                    "t": "seed_phase_done", "app": "tiktok", "ok": True,
                    "seeded_handles": [], "seed_phase_s": 0.0,
                })
                return True
        if self._is_long_session() and self._long_session_search_used:
            return False
        allowed, why = live_search_allowed(
            self.phone, "tiktok", ledger_path=self.driver.search_ledger_path, now=self.driver.wall_clock(),
        )
        if not allowed:
            log.info("tiktok seed phase deferred by budget (%s)", why)
            return False
        if not self.driver.take_niche_search():
            return False
        if self._is_long_session():
            self._long_session_search_used = True
        seeded = run_seed_phase(self.driver, self._seed_creator, self._seed_attempted)
        self._seeded |= seeded
        return seeded

    def _tap_user_row(self, row: Element, width: int) -> None:
        tap_xy = getattr(self.screen, "tap_xy", None)
        if callable(tap_xy):
            tap_x = min(int(width * 0.42), row.bounds[0] + max(40, int((row.bounds[2] - row.bounds[0]) * 0.35)))
            tap_y = (row.bounds[1] + row.bounds[3]) // 2
            tap_xy(tap_x, tap_y)
        else:
            self.driver.safe_tap(row)

    def _verify_creator_profile_handle(self) -> str:
        handle, _ = self._read_creator_profile()
        return handle

    def _read_creator_profile(self) -> tuple[str, list[Element]]:
        _, height = self.screen.size()

        def _find_handle(els: list[Element]) -> str | None:
            ta5 = next((e for e in els if e.resource_id.endswith(":id/ta5") and strip_bidi(e.text).startswith("@")), None)
            if ta5 is not None:
                return strip_bidi(ta5.text)
            at_el = next((e for e in els if e.bounds[1] < height * 0.40 and strip_bidi(e.text or e.desc).startswith("@")), None)
            if at_el is not None:
                return strip_bidi(at_el.text or at_el.desc)
            return None

        found, elements, _ = find_with_ocr_fallback(self.screen, _find_handle, filter_fn=filter_app_elements)
        return found or "", elements

    @staticmethod
    def _profile_display_name(elements: list[Element], height: int) -> str:
        handle = next((e for e in elements if e.resource_id.endswith(":id/ta5")
                       and strip_bidi(e.text).startswith("@")), None)
        if handle is None:
            return ""

        chrome = {"notifications", "share", "back", "follow", "following", "message"}
        top = handle.bounds[1]
        min_top = max(top - 180, height * 0.08)
        for element in sorted(elements, key=lambda e: e.bounds[1], reverse=True):
            if min_top <= element.bounds[1] < top:
                name = strip_bidi(element.text)
                if name and not name.startswith("@") and name.casefold() not in chrome:
                    return name
        return ""

    def _seed_creator(self, target: SeedTarget, *, seed_deadline_t: float) -> str | bool:
        allowed, why = reserve_live_search(
            self.phone, "tiktok", target.query, ledger_path=self.driver.search_ledger_path, now=self.driver.wall_clock(),
        )
        if not allowed:
            log.info("tiktok seed search skipped by budget (%s)", why)
            return False

        self.driver.emit({"t": "seed_search_attempt", "app": "tiktok", "expected": target.handle})
        self.driver.emit({"t": "step", "job": self.spec.job_id, "name": "search", "query": target.query})

        res_els = self._enter_search_and_submit(target.query)
        if res_els is None:
            self.driver.emit_search(target.query, ok=False, off_niche=False)
            return False

        _, height = self.screen.size()

        def _find_users_tab(els: list[Element]) -> Element | None:
            hits = [e for e in els if e.enabled and e.bounds[1] < height * 0.32 and e.says("Users")]
            return next((e for e in hits if e.clickable), hits[0] if hits else None)

        users_tab = _find_users_tab(res_els)
        if users_tab is None:
            users_tab, _, _ = find_with_ocr_fallback(
                self.screen,
                _find_users_tab,
                filter_fn=filter_app_elements,
            )
        if users_tab is None:
            self._return_to_foryou()
            return False

        for _ in range(3):
            if not self.driver.safe_tap(users_tab):
                self._return_to_foryou()
                return False
            self.driver.sleep(2.0)
            tab_els = filter_app_elements(self.screen.elements())
            if (
                any(e.resource_id.endswith(":id/tv_username") for e in tab_els)
                or any(e.bounds[1] < height * 0.32 and e.says("Users") and e.selected for e in tab_els)
                or not any(
                    e.bounds[1] < height * 0.32 and e.selected and not e.says("Users")
                    for e in tab_els
                )
            ):
                break
            users_tab = _find_users_tab(tab_els)
            if users_tab is None:
                break

        search_ledger = self.driver.search_ledger_path
        seed_ledger = Path(search_ledger).with_name("recent_seeds.json") if search_ledger is not None else None
        rotate = search_ledger is not None or getattr(self.phone, "serial", "") != "fake:5555"
        try:
            recent = recent_seeded_handles("tiktok", ledger_path=seed_ledger) if rotate else set()
        except OSError:
            recent = set()
            log.warning("Could not read the TikTok seed history")

        long_session = self._is_long_session()
        brand = self.driver.brand_ref()
        preferred = tuple(norm_handle_strict(handle) for handle in target.all_handles())
        allowed_handles = dict.fromkeys((*preferred, *platform_seed_allowlist(brand, "tiktok")))
        excluded = self._seed_attempted | {
            norm_handle_strict(handle) for handle in self.spec.own_handles | {self.spec.account_handle}
        }

        def _prefer_niche_handles(handles: list[str]) -> list[str]:
            if not long_session:
                return handles
            return sorted(handles, key=lambda handle: 0 if is_niche(handle, brand) else 1)

        if long_session:
            first_candidates = _prefer_niche_handles([
                handle for handle in allowed_handles if handle not in excluded and handle not in recent
            ]) + _prefer_niche_handles([
                handle for handle in allowed_handles if handle not in excluded and handle in recent
            ])
        else:
            first_candidates = _prefer_niche_handles([
                handle for handle in allowed_handles if handle not in excluded
                and (handle not in recent or handle == preferred[0])
            ])
        first = self._open_seed_profile(
            first_candidates,
            deadline=seed_deadline_t,
        )
        first_pc = (
            self.driver.search_plan.plan_creator_for(first)
            or self.driver.search_plan.plan_creator_for(target.query)
        ) if first else None
        if first_pc is not None and first_pc.id:
            self.driver.search_plan.set_active_source(first_pc.id, text=first_pc.text, kind="creator")
        else:
            self.driver.search_plan.clear_active_query()
        self.driver.emit_search(
            target.query,
            ok=bool(first),
            off_niche=False,
            kind="creator",
            preserve_active_source=True,
        )
        if not first:
            self.driver.search_plan.clear_active_query()
            self._return_to_foryou()
            return False
        try:
            count = 1 if self.spec.test_mode else (NSF2_LONG_SESSION_TARGET_VERIFIED if long_session else 3)
            verified_state = Nsf2VerifiedLoopState(self.driver, target=count) if long_session else None
            seen_videos: set[tuple[str, str, str]] = set()
            watches = self._watch_profile_videos(
                first,
                deadline=seed_deadline_t,
                count=count,
                seed=True,
                verified_state=verified_state,
                seen_videos=seen_videos,
            )
            if watches and rotate and (long_session or not verify_allowlisted_handle(first, target)):
                self._record_seed(first, seed_ledger)
                recent.add(first)

            if long_session:
                assert verified_state is not None
                total_watches = watches
                self._seed_attempted.add(first)
                excluded = excluded | {first}
                target_watch_s = float(self.spec.targets.get("watch_time_s") or 0)
                for _ in range(4):
                    eff_deadline = self._effective_deadline(seed_deadline_t)
                    if (
                        verified_state.exhausted()
                        or self.driver.clock() >= eff_deadline
                        or self.driver.watch_s >= target_watch_s
                        or not self._in_tiktok_app()
                    ):
                        break
                    if not self._back_to_seed_users():
                        break
                    fresh = _prefer_niche_handles([
                        handle for handle in allowed_handles if handle not in excluded and handle not in recent
                    ])
                    fallback = _prefer_niche_handles([
                        handle for handle in allowed_handles if handle not in excluded and handle in recent
                    ])
                    nxt = self._open_seed_profile(fresh + fallback, deadline=eff_deadline)
                    if not nxt:
                        break
                    nxt_pc = self.driver.search_plan.plan_creator_for(nxt)
                    if nxt_pc is not None and nxt_pc.id:
                        self.driver.search_plan.set_active_source(nxt_pc.id, text=nxt_pc.text, kind="creator")
                    else:
                        self.driver.search_plan.clear_active_query()
                    self._seed_attempted.add(nxt)
                    excluded = excluded | {nxt}
                    more = self._watch_profile_videos(
                        nxt,
                        deadline=seed_deadline_t,
                        count=count,
                        seed=True,
                        verified_state=verified_state,
                        seen_videos=seen_videos,
                    )
                    if more:
                        total_watches += more
                        recent.add(nxt)
                        if rotate:
                            self._record_seed(nxt, seed_ledger)
                self._return_to_foryou()
                return first if total_watches else False

            if not long_session:
                remaining = seed_watch_budget_s(
                    float(self.spec.targets.get("watch_time_s") or 0), watched_s=self.driver.watch_s,
                )
                second_deadline = min(seed_deadline_t, self.driver.clock() + remaining)
                if watches >= 3 and self.driver.clock() < second_deadline:
                    self.screen.press_back()
                    self.driver.sleep(1.2)
                    second = self._open_seed_profile(
                        [handle for handle in allowed_handles if handle != first and handle not in excluded | recent],
                        deadline=second_deadline,
                    )
                    if second:
                        sec_pc = self.driver.search_plan.plan_creator_for(second)
                        if sec_pc is not None and sec_pc.id:
                            self.driver.search_plan.set_active_source(sec_pc.id, text=sec_pc.text, kind="creator")
                        else:
                            self.driver.search_plan.clear_active_query()
                        self._seed_attempted.add(second)
                        if self._watch_profile_videos(second, deadline=second_deadline, count=count, seed=True) and rotate:
                            self._record_seed(second, seed_ledger)
            self._return_to_foryou()
            return first if watches else False
        finally:
            self.driver.search_plan.clear_active_query()

    def _back_to_seed_users(self) -> bool:
        _, height = self.screen.size()
        for _ in range(3):
            if not self._in_tiktok_app():
                return False
            els = filter_app_elements(self.screen.elements())
            if any(e.resource_id.endswith(":id/tv_username") for e in els) or any(
                e.enabled and e.bounds[1] < height * 0.32 and e.says("Users") and e.selected for e in els
            ):
                return True
            if self._on_foryou(els):
                return False
            self.screen.press_back()
            self.driver.sleep(1.2)
        if not self._in_tiktok_app():
            return False
        els = filter_app_elements(self.screen.elements())
        return any(e.resource_id.endswith(":id/tv_username") for e in els) or any(
            e.enabled and e.bounds[1] < height * 0.32 and e.says("Users") and e.selected for e in els
        )

    @staticmethod
    def _record_seed(handle: str, ledger: Path | None) -> None:
        try:
            record_seeded_handle("tiktok", handle, ledger_path=ledger)
        except OSError:
            log.warning("Could not save the TikTok seed history")

    def _open_seed_profile(self, handles: list[str], *, deadline: float) -> str:
        width, height = self.screen.size()

        def _username_rows(els: list[Element]) -> dict[str, Element]:
            return {
                norm_handle_strict(e.text): e for e in els
                if e.enabled and e.resource_id.endswith(":id/tv_username")
                and strip_bidi(e.text).isascii() and height * 0.16 < e.bounds[1] < height * 0.88
            }

        def _still_on_users_results(els: list[Element]) -> bool:
            has_profile = any(
                (e.resource_id.endswith(":id/ta5") and strip_bidi(e.text).startswith("@"))
                or (e.enabled and e.bounds[1] > height * 0.35 and e.says("Videos"))
                or e.resource_id.endswith((":id/cover", ":id/f_g"))
                for e in els
            )
            if has_profile:
                return False
            return bool(_username_rows(els)) or any(
                e.enabled and e.bounds[1] < height * 0.32 and e.says("Users")
                for e in els
            )

        retry_taps = 0
        failed_handles: set[str] = set()
        for scroll_try in range(3):
            if not handles or self.driver.clock() >= deadline:
                break
            u_els = filter_app_elements(self.screen.elements())
            rows = _username_rows(u_els)
            while not rows and retry_taps < 2 and self.driver.clock() < deadline:
                retry_btn = next(
                    (e for e in u_els if e.enabled and e.clickable and e.says("Retry") and e.bounds[1] > height * 0.35),
                    None,
                )
                if retry_btn is None or not self.driver.safe_tap(retry_btn):
                    break
                retry_taps += 1
                self.driver.sleep(2.5)
                u_els = filter_app_elements(self.screen.elements())
                rows = _username_rows(u_els)
            if not rows and not any(e.says("Users") for e in u_els):
                break
            for handle in handles:
                if handle in failed_handles:
                    continue
                row = rows.get(handle)
                if row is None:
                    continue
                self._tap_user_row(row, width)
                self.driver.sleep(2.2)
                cur = self._read_checked_elements()
                if _still_on_users_results(cur):
                    retry_row = _username_rows(cur).get(handle)
                    if retry_row is not None:
                        self._tap_user_row(retry_row, width)
                        self.driver.sleep(2.2)
                        cur = self._read_checked_elements()
                if _still_on_users_results(cur):
                    failed_handles.add(handle)
                    log.warning("tiktok seed: tap stayed on Users results for %r; skipping", handle)
                    continue
                actual, profile_elements = self._read_creator_profile()
                verified = verify_allowlisted_handle(actual, SeedTarget("", handle))
                display_name = self._profile_display_name(profile_elements, height) if verified else ""
                if display_name:
                    self._verified_display_names[verified] = display_name
                self.driver.emit({
                    "t": "seed_profile", "app": "tiktok", "expected": handle, "actual": actual,
                    "ok": bool(verified), "wrong_profile": not verified, "display_name": display_name,
                })
                if not verified:
                    log.warning("tiktok seed: wrong profile %r (expected %r)", actual, handle)
                return verified

            if scroll_try < 2 and hasattr(self.screen, "swipe_curve"):
                plan = self.driver.human.curve_swipe(
                    (width * 0.5, height * 0.72),
                    (width * 0.5, height * 0.28),
                    width=width,
                    height=height,
                    duration_s=0.55,
                )
                self.screen.swipe_curve(plan)
                self.driver.sleep(1.5)
        return ""

    @staticmethod
    def _profile_tiles(els: list[Element], width: int, height: int, *, scrolled: bool = False) -> list[Element]:
        min_y = height * (0.16 if scrolled else 0.40)
        draft_boxes = [
            e.bounds
            for e in els
            if e.area > 0
            and (
                e.resource_id.endswith(":id/tv_draft")
                or e.says("Drafts")
                or (e.text or "").strip().lower().startswith("drafts")
            )
        ]

        def _is_draft_tile(e: Element) -> bool:
            x1, y1, x2, y2 = e.bounds
            return any(x1 < d[2] and x2 > d[0] and y1 < d[3] and y2 > d[1] for d in draft_boxes)

        return sorted(
            [
                e for e in els
                if e.enabled and e.clickable and e.bounds[1] > min_y
                and e.area >= (width * height) * 0.03
                and (e.resource_id.endswith((":id/f_g", ":id/cover")) or e.desc.lower().startswith("video"))
                and not _is_draft_tile(e)
            ],
            key=lambda e: (e.bounds[1], e.bounds[0]),
        )

    def _profile_still_verified(self, handle: str, els: list[Element], *, scrolled: bool) -> bool:
        if not self._in_tiktok_app():
            return False
        if is_real_video_player("tiktok", els) or self._on_foryou(els):
            return False
        width, height = self.screen.size()
        ta5 = next((e for e in els if e.resource_id.endswith(":id/ta5") and strip_bidi(e.text).startswith("@")), None)
        at_el = ta5 or next((e for e in els if e.bounds[1] < height * 0.40 and strip_bidi(e.text or e.desc).startswith("@")), None)
        if at_el is not None:
            return handles_equal(strip_bidi(at_el.text or at_el.desc), handle)
        if not scrolled:
            return handles_equal(self._verify_creator_profile_handle(), handle)
        if any(e.resource_id.endswith(":id/tv_username") for e in els) or any(
            e.enabled and e.bounds[1] < height * 0.30 and e.says("Top") for e in els
        ):
            return False
        display_name_key = self._verified_display_names.get(norm_handle_strict(handle), "").casefold()
        has_header_hint = (
            any(e.enabled and e.says("Videos") and e.bounds[1] < height * 0.65 for e in els)
            or any(e.resource_id.endswith(":id/tv_play_count") for e in els)
            or (
                bool(display_name_key)
                and any(
                    e.bounds[1] < height * 0.20 and strip_bidi(e.text).casefold() == display_name_key
                    for e in els
                )
            )
        )
        return has_header_hint and bool(self._profile_tiles(els, width, height, scrolled=True))

    def _video_identity(
        self, cur: list[Element], handle: str, display_name_key: str,
    ) -> tuple[bool, tuple[str, str, str]]:
        if not self._in_tiktok_app():
            return False, ("", "", "")
        if not is_real_video_player("tiktok", cur) or self._is_ad_or_live(cur):
            return False, ("", "", "")
        creator, caption = self._extract_meta(cur)
        caption_key = " ".join(caption.casefold().split())
        post_time, music_text = (
            next((strip_bidi(e.text).casefold() for e in cur if e.resource_id.endswith(field) and e.text), "")
            for field in (":id/tv_post_time", ":id/ptm")
        )
        creator_matches = handles_equal(creator, handle) or (
            bool(display_name_key) and strip_bidi(creator).casefold() == display_name_key
        )
        if not creator_matches or not caption_key:
            return False, ("", "", "")
        return True, (caption_key, post_time, music_text)

    @staticmethod
    def _is_tiktok_photo_post(els: list[Element]) -> bool:
        if any(e.resource_id.endswith(":id/video_seek_bar") for e in els):
            return False
        if any(e.resource_id.endswith((":id/rdd", ":id/rdl", ":id/rdp", ":id/rdh")) for e in els):
            return True
        return sum(1 for e in els if e.resource_id.endswith(":id/title") and (e.text or "").strip()) >= 2

    def _watch_profile_videos(
        self,
        handle: str,
        *,
        deadline: float,
        count: int,
        seed: bool = False,
        verified_state: Nsf2VerifiedLoopState | None = None,
        seen_videos: set[tuple[str, str, str]] | None = None,
    ) -> int:
        width, height = self.screen.size()
        long_session = seed and self._is_long_session()
        watched_full = 0
        if seen_videos is None:
            seen_videos = set()
        seen_watch_ids: set[str] = set()
        display_name_key = self._verified_display_names.get(norm_handle_strict(handle), "").casefold()
        target_watch_s = float(self.spec.targets.get("watch_time_s") or 0)
        max_pages = 12 if long_session else 1
        empty_pages = 0
        scrolled = False
        non_niche_skips = 0
        max_non_niche_skips = 6
        non_niche_exhausted = False
        brand = self.driver.brand_ref()

        min_watch_s = 1.0 if self.spec.test_mode else 3.0

        def _done_for_count() -> bool:
            return verified_state.exhausted() if verified_state is not None else watched_full >= count

        for page_idx in range(max_pages):
            eff_deadline = self._effective_deadline(deadline)
            if (
                _done_for_count()
                or (eff_deadline - self.driver.clock()) < min_watch_s
                or self.driver.watch_s >= target_watch_s
            ):
                break
            if not self._in_tiktok_app():
                break
            cp_els = self._read_checked_elements()
            if page_idx == 0:
                vtab = next((e for e in cp_els if e.enabled and e.says("Videos") and height * 0.35 <= e.bounds[1] <= height * 0.65), None)
                if vtab is not None and not vtab.selected:
                    self.driver.safe_tap(vtab)
                    self.driver.sleep(1.5)
                    cp_els = filter_app_elements(self.screen.elements())
                if not long_session and getattr(self.driver, "watch_variety_deep_scroll", True):
                    deep_swipes = plan_deep_scrolls(self.driver.variety_rng, test_mode=self.spec.test_mode, min_swipes=1, max_swipes=2)
                    if deep_swipes:
                        scroll_surface_deeper(self.driver, self.screen, swipes=deep_swipes, pause_s=1.2)
                        scrolled = True
                        cp_els = self._read_checked_elements()
            elif not self._profile_still_verified(handle, cp_els, scrolled=scrolled):
                break

            tiles = self._profile_tiles(cp_els, width, height, scrolled=scrolled)
            if page_idx == 0:
                for _ in range(2):
                    if tiles:
                        break
                    self.driver.sleep(1.5)
                    cp_els = self._read_checked_elements()
                    tiles = self._profile_tiles(cp_els, width, height, scrolled=scrolled)
            tiles = select_diverse_candidates(
                tiles,
                watched_memory=self.driver.watched_memory,
                brand=self.driver.watched_brand_key(),
                platform="tiktok",
                label_fn=lambda t: f"{t.text} {t.desc}".strip(),
                rng=self.driver.variety_rng,
                now=self.driver.wall_clock(),
                test_mode=self.spec.test_mode or long_session,
            )
            if not tiles:
                break

            page_watched_before = watched_full
            profile_lost = False
            for tile in tiles:
                eff_deadline = self._effective_deadline(deadline)
                if (
                    _done_for_count()
                    or (eff_deadline - self.driver.clock()) < min_watch_s
                    or self.driver.watch_s >= target_watch_s
                ):
                    break
                if not self._in_tiktok_app():
                    profile_lost = True
                    break
                if not self.driver.safe_tap(tile):
                    continue
                self.driver.sleep(2.0)
                cur = self._read_checked_elements()
                if any(
                    e.resource_id.endswith(":id/tf5")
                    or (e.bounds == tile.bounds and e.resource_id == tile.resource_id)
                    for e in cur
                ):
                    continue  # The tap stayed on the grid.

                max_player_steps = (
                    (
                        max(1, verified_state.max_raw_attempts - verified_state.raw_full_watches + 6)
                        if verified_state is not None
                        else max(1, count - watched_full + 4)
                    )
                    if long_session
                    else 1
                )
                returned_to_profile = False
                tile_watched_before = watched_full
                ad_skips = 0
                dup_skips = 0
                for step_idx in range(max_player_steps):
                    eff_deadline = self._effective_deadline(deadline)
                    if (
                        _done_for_count()
                        or (eff_deadline - self.driver.clock()) < min_watch_s
                        or self.driver.watch_s >= target_watch_s
                    ):
                        break
                    if step_idx > 0:
                        self.driver._do_swipe_plan(self.driver.human.feed_swipe(width, height))
                        self.driver.sleep(0.6)
                        cur = self._read_checked_elements()
                        if seed and long_session and self._is_ad_or_live(cur) and ad_skips < 2:
                            ad_skips += 1
                            if step_idx + 1 < max_player_steps:
                                continue
                            break
                    valid, video_key = self._video_identity(cur, handle, display_name_key)
                    if step_idx > 0 and valid and video_key in seen_videos:
                        x_center = self.driver.human.persona.swipe_x_bias if self.driver.human.persona is not None else 0.54
                        x0 = max(0.22 * width, min(0.78 * width, x_center * width))
                        retry_plan = self.driver.human.curve_swipe(
                            (x0, 0.80 * height),
                            (x0, 0.20 * height),
                            width=width,
                            height=height,
                            duration_s=0.48,
                            clamp_edges=True,
                        )
                        self.driver._do_swipe_plan(retry_plan)
                        self.driver.sleep(0.6)
                        cur = self._read_checked_elements()
                        valid, video_key = self._video_identity(cur, handle, display_name_key)
                    if (
                        step_idx > 0
                        and seed
                        and long_session
                        and not valid
                        and is_real_video_player("tiktok", cur)
                        and ad_skips < 2
                    ):
                        ad_skips += 1
                        if step_idx + 1 < max_player_steps:
                            continue
                        break
                    if step_idx > 0 and seed and long_session and valid and video_key in seen_videos and dup_skips < 2:
                        dup_skips += 1
                        if step_idx + 1 < max_player_steps:
                            continue
                        break
                    if not valid or video_key in seen_videos:
                        break
                    ad_skips = 0
                    dup_skips = 0
                    if seed and long_session:
                        from .playback_proof import stable_watch_id

                        wid_author, wid_caption = self._extract_meta(cur)
                        wid = stable_watch_id(
                            "tiktok",
                            wid_author or handle,
                            wid_caption,
                            post_time=video_key[1],
                            music_text=video_key[2],
                        )
                        if wid and wid in seen_watch_ids:
                            seen_videos.add(video_key)
                            if step_idx + 1 < max_player_steps:
                                continue
                            break
                    else:
                        wid = ""
                    distinct_title = " | ".join(part for part in video_key if part)
                    if self.driver.has_watched_video(video_id=wid, creator=handle, title=distinct_title):
                        seen_videos.add(video_key)
                        if step_idx + 1 < max_player_steps:
                            continue
                        break
                    if self._is_ad_or_live(cur):
                        seen_videos.add(video_key)
                        if step_idx + 1 < max_player_steps:
                            continue
                        break
                    if (not seed or long_session) and self._is_tiktok_photo_post(cur):
                        seen_videos.add(video_key)
                        if step_idx + 1 < max_player_steps:
                            continue
                        break
                    if not seed:
                        author, caption = self._extract_meta(cur)
                        sig = extract_niche_signals(
                            "tiktok",
                            cur,
                            creator=author,
                            caption=caption,
                            screen_size=self.screen.size(),
                        )
                        match_author = sig.primary_handle or author
                        if not self.driver.is_niche_text(
                            sig.text or f"{author} {caption}".strip(),
                            creator=match_author,
                        ):
                            if non_niche_skips >= max_non_niche_skips:
                                non_niche_exhausted = True
                                break
                            seen_videos.add(video_key)
                            non_niche_skips += 1
                            if step_idx + 1 < max_player_steps:
                                continue
                            break
                    elif seed and long_session:
                        author, caption = self._extract_meta(cur)
                        sig = extract_niche_signals(
                            "tiktok",
                            cur,
                            creator=author,
                            caption=caption,
                            screen_size=self.screen.size(),
                        )
                        match_author = sig.primary_handle or author
                        if (
                            author and caption
                            and not is_niche(
                                sig.text or f"{author} {caption}",
                                brand,
                                creator_handle=match_author,
                            )
                        ):
                            if non_niche_skips >= max_non_niche_skips:
                                non_niche_exhausted = True
                                break
                            seen_videos.add(video_key)
                            non_niche_skips += 1
                            if step_idx + 1 < max_player_steps:
                                continue
                            break
                    full_watch = False
                    stop_for_count = False
                    min_s = 1.0 if self.spec.test_mode else 3.0
                    try:
                        eff_deadline = self._effective_deadline(deadline)
                        limit_s = min(eff_deadline - self.driver.clock(), target_watch_s - self.driver.watch_s)
                        before_watch_s = self.driver.watch_s
                        spent, full_watch = self.driver.watch_niche_item(
                            cur, limit_s=limit_s, min_watch_s=min_s, keep_open=True,
                        )
                        if spent > 0 and abs((before_watch_s + spent) - self.driver.watch_s) < 1e-9:
                            self.driver.watch_s = before_watch_s + spent
                        item = self.driver.item
                        if spent > 0 and item is not None:
                            seen_videos.add(video_key)
                            self.driver.record_watched_video(video_id=wid, creator=handle, title=distinct_title)
                            if wid:
                                seen_watch_ids.add(wid)
                            self.driver.videos_seen += 1
                            if full_watch:
                                non_niche_skips = 0
                            watched_full += int(full_watch)
                            if seed:
                                self.driver.emit({
                                    "t": "seed_watch", "app": "tiktok", "handle": handle, "kind": "video",
                                    "full_watch": full_watch, "length_source": item["len_src"],
                                    "est_len_s": item["est_len_s"], "watch_s": round(spent, 2),
                                })
                            if full_watch:
                                from .niche_writes import maybe_follow_inline_niche_creator, maybe_like_current_niche_item

                                tt_author, tt_caption = self._extract_meta(cur)
                                tt_tid = stable_target_id(
                                    "tiktok", tt_author or handle, tt_caption or "|".join(video_key),
                                )
                                if seed:
                                    self.driver.report_niche_video_discoveries(
                                        creator=tt_author or handle,
                                        title_or_caption=tt_caption,
                                    )
                                maybe_like_current_niche_item(
                                    self, cur, target_id=tt_tid, author_handle=tt_author or handle, caption=tt_caption,
                                )
                                maybe_follow_inline_niche_creator(
                                    self, cur, author_handle=tt_author or handle,
                                )
                        stop_for_count = (
                            verified_state.record_full_watch()
                            if (verified_state is not None and full_watch)
                            else _done_for_count()
                        )
                        if seed and full_watch and stop_for_count:
                            self.screen.press_back()
                            self.driver.sleep(1.2)
                            if not long_session or (verified_state is None or verified_state.target_reached()):
                                self._follow_seed_profile(handle)
                            returned_to_profile = True
                    finally:
                        self.driver.end_item()
                    if returned_to_profile:
                        break
                    if (
                        not long_session
                        or stop_for_count
                        or self.driver.clock() >= self._effective_deadline(deadline)
                        or self.driver.watch_s >= target_watch_s
                    ):
                        break

                if returned_to_profile:
                    break
                self.screen.press_back()
                self.driver.sleep(1.2)
                after_back = filter_app_elements(self.screen.elements())
                if not self._profile_still_verified(handle, after_back, scrolled=scrolled):
                    profile_lost = True
                    break
                if non_niche_exhausted or (long_session and (watched_full - tile_watched_before) >= 2):
                    break

            if profile_lost or _done_for_count() or not long_session or non_niche_exhausted:
                break
            eff_deadline = self._effective_deadline(deadline)
            if self.driver.clock() >= eff_deadline or self.driver.watch_s >= target_watch_s:
                break
            if watched_full == page_watched_before:
                empty_pages += 1
                if empty_pages >= 2:
                    break
            else:
                empty_pages = 0
            if page_idx + 1 < max_pages:
                self._swipe_up_vertical(start_y=0.78, end_y=0.25, duration_s=0.55, pause_s=1.5)
                scrolled = True
        return watched_full

    def _follow_seed_profile(self, handle: str) -> None:
        target_id = f"handle:@{handle}"
        if ((self.spec.day_index <= 1 and not self.driver.is_vtubers_test_brand())
                or self.driver.remaining("follows") <= 0
                or not self.driver.can_write("follow") or self.driver.has_engaged("follow", target_id)):
            return
        if not handles_equal(self._verify_creator_profile_handle(), handle):
            return
        elements = filter_app_elements(self.screen.elements())
        follow, already = find_profile_follow_button(elements, platform="tiktok")
        if not already and follow is not None and self.driver.safe_tap(follow):
            self.driver.sleep(1.2)
            self.driver.emit_engagement("follow", target_id, target_kind="channel", author_handle=handle)

    def _search_steer(self, query: str, *, off_niche: bool = False, max_videos: int | None = None) -> None:
        if self._is_long_session() and self._long_session_search_used:
            return
        if not off_niche and not self.driver.take_niche_search():
            return
        if self.spec.seed_and_steer:
            allowed, _ = reserve_live_search(self.phone, "tiktok", query, ledger_path=self.driver.search_ledger_path, now=self.driver.wall_clock())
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
        self._watch_search_videos(query, res_els, off_niche=off_niche, max_videos=max_videos)

    def _watch_search_videos(
        self,
        query: str,
        res_els: list[Element],
        *,
        off_niche: bool,
        max_videos: int | None,
    ) -> bool:
        width, height = self.screen.size()

        def _extract_tiles(elements: list[Element]) -> list[Element]:
            return sorted(
                [
                    e for e in elements
                    if e.bounds[1] > height * 0.22
                    and e.area >= (width * height) * 0.03
                    and is_safe_search_tile(e, elements)
                ],
                key=lambda e: (e.bounds[1], e.bounds[0]),
            )
        try:
            tiles: list[Element] = []
            for attempt in range(3):
                if attempt > 0:
                    res_els = filter_app_elements(self.screen.elements())
                videos_tab = find_exact(res_els, "Videos")
                if videos_tab is not None:
                    self.driver.safe_tap(videos_tab)
                    self.driver.sleep(2.0)
                    res_els = filter_app_elements(self.screen.elements())
                tiles = _extract_tiles(res_els)
                if tiles:
                    break
                if attempt < 2:
                    self.driver.sleep(1.5)
                    self._dismiss_overlays()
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
                    platform="tiktok",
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
                        platform="tiktok",
                        label_fn=lambda e: f"{e.text} {e.desc}".strip(),
                        rng=self.driver.variety_rng,
                        now=self.driver.wall_clock(),
                        test_mode=self.spec.test_mode,
                    )
            if not tiles or not self.driver.safe_tap(tiles[0]):
                self.driver.emit_search(query, ok=False, off_niche=off_niche)
                self._return_to_foryou()
                return False
            self.driver.sleep(2.0)
            target_watch_s = float(self.spec.targets.get("watch_time_s") or 0)
            count = max_videos if max_videos is not None else (1 if self.spec.test_mode else self.driver.rng.randint(2, 3))
            watched = False
            watched_count = 0
            watched_skips = 0
            for _ in range(count + MAX_CONSECUTIVE_WATCHED_SKIPS):
                if watched_count >= count:
                    break
                cur = self._read_checked_elements()
                if self.spec.seed_and_steer and not is_real_video_player("tiktok", cur):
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
                        sig = extract_niche_signals(
                            "tiktok",
                            after_els,
                            creator=creator,
                            caption=caption,
                            screen_size=self.screen.size(),
                        )
                        niche_creator = sig.primary_handle or creator
                        niche_text = sig.text or f"{creator} {caption}".strip()
                        matched = self.driver.is_niche_text(niche_text, creator=niche_creator)
                        if caption:
                            self.driver.record_watched_video(creator=creator, title=caption)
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
                            tid = stable_target_id("tiktok", creator, caption or query)
                            if tid:
                                if matched and niche_creator:
                                    self.driver.observe_niche_clip(
                                        creator=niche_creator,
                                        caption=caption or query,
                                        niche_text=niche_text,
                                        clip_id=tid,
                                    )
                                rem_s = max(1.0, (target_watch_s - self.driver.watch_s) / AVG_FEED_ITEM_S) if target_watch_s > self.driver.watch_s else max(1.0, float(count - watched_count + 1))
                                self._maybe_engage(after_els, tid, creator, caption or query, rem_s)
                finally:
                    if first_watch and watched:
                        # The search event closes the current item, so emit it after engagement.
                        self.driver.emit_search(query, ok=True, off_niche=off_niche)
                    else:
                        self.driver.end_item()
                if watched_count < count:
                    self.driver.swipe_next_feed_item()
            if not watched:
                self.driver.emit_search(query, ok=False, off_niche=off_niche)
            self._return_to_foryou()
            return watched
        finally:
            self.driver.search_plan.clear_active_query()

    @staticmethod
    def _tiktok_live_kind(app_els: list[Element]) -> str:
        from ..engage import is_live_overlay_text

        parts: list[str] = []
        for e in app_els:
            if e.resource_id.endswith((":id/title", ":id/desc")):
                continue
            txt = f"{e.text} {e.desc}".strip()
            if not txt:
                continue
            low = txt.lower()
            if "read or add comments" in low:
                continue
            parts.append(txt)
        return is_live_overlay_text(" ".join(parts))

    @classmethod
    def _on_foryou(cls, els: list[Element]) -> bool:
        app = filter_app_elements(els)
        if any(e.says("Edit profile") or e.says("Videos") for e in app):
            return False
        if cls._tiktok_live_kind(app) == "live_room":
            return False
        return any(e.says("For You") for e in app)

    def _return_to_foryou(self) -> None:
        for _ in range(5):
            els = self.screen.elements()
            if self._on_foryou(els):
                return
            is_own_prof = any(e.says("Edit profile") or e.resource_id.endswith(":id/ta5") for e in filter_app_elements(els))
            if (is_own_prof or (PROFILE.matches(els) and not any(e.says("For You") for e in els))) and self.poster._tap_nav("Home"):
                for _ in range(3):
                    self.driver.sleep(1.0)
                    if self._on_foryou(self.screen.elements()):
                        return
                continue
            self.screen.press_back()
            self.driver.sleep(1.2)
        if self.poster._tap_nav("Home"):
            for _ in range(3):
                self.driver.sleep(1.0)
                if self._on_foryou(self.screen.elements()):
                    return

    def _chain_feed_creator(self, elements: list[Element], creator: str, *, target_watch_s: float) -> None:
        handle = norm_handle_strict(creator)
        remaining = target_watch_s - self.driver.watch_s
        if (remaining <= 0 or not handle or handle in self._chained_creators
                or self.driver.is_own_handle(handle)
                or not is_real_video_player("tiktok", elements)):
            return
        title = next((e for e in elements if e.enabled and e.resource_id.endswith(":id/title")
                      and handles_equal(e.text, handle)), None)
        if title is None or not self.driver.safe_tap(title):
            return
        self.driver.search_plan.clear_active_query()
        self._chained_creators.add(handle)
        deadline = self.driver.clock() + remaining
        self.driver.sleep(1.5)
        if handles_equal(self._verify_creator_profile_handle(), handle):
            self._watch_profile_videos(handle, deadline=deadline, count=self.driver.rng.randint(2, 3), seed=False)
        self._return_to_foryou()

    def _feed_loop(self) -> None:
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
        seen_fyp_texts: list[str] = []
        seen_fyp_img_hits: list[bool] = []
        seen_feed_keys: set[str] = set()

        remaining_iters = _MAX_ITERS
        previous_watch_s = self.driver.watch_s
        while self.driver.watch_s < target_watch_s:
            # Seed-and-steer spends many iterations on short skips. Bound stalls
            # without treating those watches as stalled progress.
            if self.spec.seed_and_steer and self.driver.watch_s > previous_watch_s:
                remaining_iters = _MAX_ITERS
            if remaining_iters == 0:
                break
            remaining_iters -= 1
            previous_watch_s = self.driver.watch_s
            els = self.screen.elements()
            self.driver.check_environment(els)
            if getattr(self.driver, "recovered_focus", False):
                els = self.screen.elements()
            if not self._on_foryou(els):
                self._return_to_foryou()
                els = self.screen.elements()

            app_els = filter_app_elements(els)
            live_kind = self._tiktok_live_kind(app_els)
            if live_kind == "live_room":
                log.info("tiktok warmup: exiting LIVE room")
                self.screen.press_back()
                self.driver.sleep(1.0)
                continue
            if live_kind == "live_preview":
                log.info("tiktok warmup: skipping LIVE preview")
                self.driver.videos_seen += 1
                self.driver.swipe_next_feed_item()
                continue

            if self._is_ad_or_live(app_els):
                self.driver.begin_item("ad", mode="ad")
                self.driver.watch_slice_loop(1.5 if self.spec.test_mode else self.driver.rng.uniform(3.5, 6.5))
                self.driver.videos_seen += 1
                self.driver.swipe_next_feed_item()
                continue

            creator, caption = self._extract_meta(app_els)
            own_handles = set(self.spec.own_handles) | ({self.spec.account_handle} if self.spec.account_handle else set())
            if is_own_account(creator, own_handles):
                log.info("tiktok warmup: skipping own account @%s", norm_handle(creator))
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

            combined = f"{creator} {caption}".strip()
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
            enriched = enrich_feed_niche("tiktok", self.screen, app_els, **enrich_kw)
            app_els = enriched.elements
            creator = enriched.creator or creator
            caption = enriched.caption or caption
            combined = f"{creator} {caption}".strip()
            sig = enriched.signals
            niche_text = sig.text or combined
            niche_creator = sig.primary_handle or creator
            img_reason = enriched.reason if enriched.source == "local_image" else ""
            img_dhash = enriched.image_dhash if enriched.source == "local_image" else ""

            live_kind = self._tiktok_live_kind(app_els)
            if live_kind == "live_room":
                log.info("tiktok warmup: exiting LIVE room")
                self.screen.press_back()
                self.driver.sleep(1.0)
                continue
            if live_kind == "live_preview":
                log.info("tiktok warmup: skipping LIVE preview")
                self.driver.videos_seen += 1
                self.driver.swipe_next_feed_item()
                continue

            if self._is_ad_or_live(app_els):
                self.driver.begin_item("ad", mode="ad")
                self.driver.watch_slice_loop(1.5 if self.spec.test_mode else self.driver.rng.uniform(3.5, 6.5))
                self.driver.videos_seen += 1
                self.driver.swipe_next_feed_item()
                continue

            if is_own_account(niche_creator or creator, own_handles) or is_own_account(creator, own_handles):
                log.info("tiktok warmup: skipping own account @%s", norm_handle(niche_creator or creator))
                self.driver.swipe_next_feed_item()
                continue

            fyp_entry = (niche_text or img_reason).strip()
            if fyp_entry:
                seen_fyp_texts.append(fyp_entry)
                seen_fyp_img_hits.append(bool(img_reason))

            off_owed = max(0, off_quota - self.driver.off_niche_videos)
            kind = self.driver.clip_kind(
                niche_text, off_owed=off_owed, creator=niche_creator, ocr_text=sig.ocr_text, image_reason=img_reason,
            )
            matched = kind == "niche"
            off_item = kind in ("off", "owed")
            if matched:
                min_s = 1.0 if self.spec.test_mode else 3.0
                rem_session = max(1.0, target_watch_s - self.driver.watch_s) if self.spec.test_mode else None
                watch_s, _ = self.driver.watch_niche_item(
                    app_els, limit_s=rem_session, min_watch_s=min_s, keep_open=True, image_reason=img_reason,
                )
                if rem_session is not None and watch_s <= 0:
                    break
                is_skip = False
            else:
                item = self.driver.begin_item(
                    kind, texts=[f"{e.text} {e.desc}" for e in app_els], image_reason=img_reason,
                )
                if self.spec.seed_and_steer and kind in ("off", "unknown"):
                    item["mode"] = "quick_skip"
                    watch_s, is_skip = self.driver.rng.uniform(1.5, 3.0), True
                else:
                    plan = plan_item_watch(
                        self.driver.rng, kind=kind, est_len_s=item["est_len_s"], skip_streak=skip_streak,
                        test_mode=self.spec.test_mode,
                    )
                    item["mode"] = plan.mode
                    watch_s, is_skip = plan.watch_s, plan.is_skip
                rem_session = max(1.0, target_watch_s - self.driver.watch_s)
                watch_s = min(watch_s, rem_session) if self.spec.test_mode else watch_s
                watch_s = self.driver.watch_slice_loop(watch_s)
            self.driver.videos_seen += 1
            if off_item:
                self.driver.off_niche_videos += 1
                off_streak += 1
            elif matched:
                off_streak = 0
            skip_streak = skip_streak + 1 if is_skip else 0

            fresh_els = filter_app_elements(self.screen.elements())
            f_creator, f_caption = self._extract_meta(fresh_els)
            same_creator = not norm_handle(creator) or not norm_handle(f_creator) or norm_handle(creator) == norm_handle(f_creator)
            creator = f_creator or creator
            raw_f_sig = extract_niche_signals(
                "tiktok",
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
            if combined and feed_key not in seen_feed_keys:
                seen_feed_keys.add(feed_key)
                self.driver.emit(
                    {
                        "t": "feed_item",
                        "app": "tiktok",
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
                platform="tiktok",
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
            tid_rec = stable_target_id("tiktok", creator, caption)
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
                tid = stable_target_id("tiktok", creator, caption)
                if tid:
                    self._maybe_engage(
                        fresh_els,
                        tid,
                        creator,
                        caption,
                        max(1.0, (target_watch_s - self.driver.watch_s) / AVG_FEED_ITEM_S),
                    )

            if not is_own_fresh and self.spec.seed_and_steer and matched and self.driver.niche_watch_share() < 0.85:
                self.driver.end_item()
                self._chain_feed_creator(fresh_els, creator, target_watch_s=target_watch_s)
            elif (
                not is_own_fresh
                and not self._is_long_session()
                and matched
                and should_visit_niche_profile(
                    self.driver, visits_done=profile_visits, max_visits=1, watch_left_s=target_watch_s - self.driver.watch_s,
                )
            ):
                profile_visits += 1
                self.driver.end_item()
                self._chain_feed_creator(fresh_els, creator, target_watch_s=target_watch_s)

            if not self.spec.search_stream and not self._is_long_session() and off_streak >= 5 and re_searches < 2 and self.driver.watch_s < target_watch_s:
                may_reseed = (
                    self.spec.seed_and_steer
                    and self.driver.niche_watch_share() < 0.85
                    and self.driver.niche_search_left()
                    and live_search_allowed(
                        self.phone, "tiktok", ledger_path=self.driver.search_ledger_path, now=self.driver.wall_clock(),
                    )[0]
                )
                if may_reseed:
                    re_searches += 1
                    off_streak = 0
                    self._run_seed_phase()
                    self._return_to_foryou()
                    continue
                if not self.spec.seed_and_steer and self.driver.niche_search_left():
                    re_q = self.driver.next_planned_query(for_re_search=True)
                    if re_q:
                        re_searches += 1
                        off_streak = 0
                        self._search_steer(re_q, off_niche=False, max_videos=1 if self.spec.test_mode else 2)
                        continue

            if not self.spec.search_stream and not self._is_long_session() and not off_searched and off_quota > 0:
                shortfall = off_niche_shortfall(off_quota, self.driver.off_niche_videos, self.driver.watch_s, target_watch_s)
                if shortfall > 0:
                    off_searched = True
                    q = pick_off_niche_query(self.driver.rng, self.spec.niche_keywords, self.spec.off_niche_queries)
                    self._search_steer(q, off_niche=True, max_videos=min(2, shortfall))
                    continue

            if self.driver.watch_s < target_watch_s:
                if self.spec.seed_and_steer or not self.driver.maybe_scroll_back():
                    self.driver.swipe_next_feed_item()

        fyp_img_iter = iter(seen_fyp_img_hits)

        def _fyp_matcher(txt: str) -> bool:
            return next(fyp_img_iter, False) or self.driver.is_niche_text(txt)

        fyp_eval = evaluate_fyp_niche_ratio(
            seen_fyp_texts,
            self.spec.niche_keywords,
            min_ratio=0.60,
            matcher=_fyp_matcher,
        )
        self.driver.fyp_niche_ratio = float(fyp_eval["ratio"])
        self.driver.fyp_gate_passed = bool(fyp_eval["ok"])
        if "fyp_niche_min_60pct" in (self.spec.gates or ()) or seen_fyp_texts:
            self.driver.emit({"t": "gate", "name": "fyp_niche_min_60pct", **fyp_eval})

    def _maybe_engage(self, els: list[Element], tid: str, creator: str, caption: str, est_left: float) -> None:
        if not tid or self.driver.is_own_handle(creator):
            return
        width, _ = self.screen.size()
        state = {"els": els, "liked_here": False, "did_action": False}

        def _refresh() -> list[Element]:
            if state["did_action"]:
                state["els"] = filter_app_elements(self.screen.elements())
                state["did_action"] = False
            return state["els"]

        def _do_like_and_save() -> None:
            cur = _refresh()
            l_owed = likes_owed(
                self.driver.effective_target("likes"),
                self.driver.likes,
                self.driver.effective_target("saves"),
                self.driver.saves,
            )
            if l_owed > 0 and not self.driver.has_engaged("like", tid):
                like_btn = self._find_rail_button(cur, width, ("liked", "unlike", "remove like", "like video", "like"))
                cur_item = getattr(self.driver, "item", None)
                item_ok_for_backfill = cur_item is None or (
                    isinstance(cur_item, dict)
                    and cur_item.get("kind") == "niche"
                    and cur_item.get("mode") != "quick_skip"
                )
                if like_btn is not None and is_already_liked(like_btn) and item_ok_for_backfill:
                    self.driver.emit_engagement("like", tid, author_handle=norm_handle(creator), backfill=True)
                    state["liked_here"] = True
                elif (
                    like_btn is not None
                    and self.driver.rng.random() < niche_like_probability(self.driver, l_owed, est_left)
                    and self.driver.can_write("like")
                    and self.driver.safe_tap(like_btn)
                ):
                    if isinstance(self.phone, AdbPhone) and not self.spec.test_mode:
                        self.driver.sleep(0.6)
                        chk_els = filter_app_elements(self.screen.elements())
                        chk_btn = self._find_rail_button(chk_els, width, ("liked", "unlike", "remove like", "like video", "like"))
                        liked_now = chk_btn is not None and is_already_liked(chk_btn)
                        if not liked_now and chk_btn is not None:
                            chk_creator, _ = self._extract_meta(chk_els)
                            if not chk_creator or norm_handle(chk_creator) == norm_handle(creator):
                                heart_icon = next(
                                    (e for e in chk_els if e.enabled and e.resource_id.endswith(":id/gfv") and e.bounds[0] >= width * 0.72),
                                    None,
                                )
                                self.driver.safe_tap(heart_icon or chk_btn)
                                self.driver.sleep(0.6)
                                chk_els = filter_app_elements(self.screen.elements())
                                chk_btn = self._find_rail_button(chk_els, width, ("liked", "unlike", "remove like", "like video", "like"))
                                liked_now = chk_btn is not None and is_already_liked(chk_btn)
                        log.info(
                            "tiktok like verify: creator=%r liked_now=%s desc=%r",
                            creator[:32],
                            liked_now,
                            (chk_btn.desc if chk_btn is not None else "")[:40],
                        )
                        state["els"] = chk_els
                    self.driver.emit_engagement("like", tid, author_handle=norm_handle(creator), niche=caption[:80])
                    state["liked_here"] = True
                    state["did_action"] = True
            s_owed = self.driver.remaining("saves")
            if state["liked_here"] and s_owed > 0 and not self.driver.has_engaged("save", tid):
                if self.driver.rng.random() < save_probability(
                    s_owed, max(1, l_owed), self.spec.test_mode
                ) and self.driver.can_write("save"):
                    self.driver.sleep(save_delay_s(self.driver.rng, self.spec.test_mode))
                    cur = filter_app_elements(self.screen.elements())
                    state["els"] = cur
                    save_btn = self._find_rail_button(cur, width, ("favorites", "favorite", "bookmark"))
                    if save_btn is not None and self.driver.safe_tap(save_btn):
                        self.driver.emit_engagement("save", tid, author_handle=norm_handle(creator), niche=caption[:80])
                        state["did_action"] = True

        def _do_comment() -> None:
            cur = _refresh()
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
                    cur = _refresh()
                    if self._follow_creator(cur, width, expected_creator=creator):
                        self.driver.emit_engagement(
                            "follow",
                            f"handle:@{handle_key}",
                            target_kind="channel",
                            author_handle=handle_key,
                        )
                        state["did_action"] = True

        actions = [_do_like_and_save, _do_comment, _do_follow]
        if not self.spec.test_mode:
            self.driver.rng.shuffle(actions)
        for step_fn in actions:
            step_fn()

    def _find_rail_button(self, els: list[Element], width: int, keywords: tuple[str, ...]) -> Element | None:
        cands = [
            e for e in els
            if e.enabled and e.bounds[0] >= width * 0.72
            and any(k in f"{e.desc} {e.text}".lower() for k in keywords)
            and "share" not in f"{e.desc} {e.text}".lower()
        ]
        if not cands:
            return None
        clickable = [e for e in cands if e.clickable]
        return clickable[0] if clickable else cands[0]

    def _read_comments(self, els: list[Element], width: int) -> bool:
        btn = self._find_rail_button(els, width, ("read or add comments", "comments", "comment"))
        if btn is None or not self.driver.safe_tap(btn):
            return False
        self.driver.sleep(1.8)
        self._dismiss_play_sheet()
        self.driver.scroll_comment_sheet()
        if self.driver.try_comment_like():
            c_els = filter_app_elements(self.screen.elements())
            _, height = self.screen.size()
            heart = next(
                (
                    e
                    for e in c_els
                    if e.enabled
                    and e.clickable
                    and e.bounds[0] >= width * 0.78
                    and height * 0.38 <= e.bounds[1] <= height * 0.88
                    and "like" in f"{e.desc} {e.text}".lower()
                    and "liked" not in f"{e.desc} {e.text}".lower()
                ),
                None,
            )
            if heart is not None and self.driver.safe_tap(heart):
                self.driver.note_comment_like()
                self.driver.sleep(0.5)
        self._return_to_foryou()
        return True

    def _post_comment(self, els: list[Element], width: int, text: str) -> bool:
        btn = self._find_rail_button(els, width, ("read or add comments", "comments", "comment"))
        if btn is None or not self.driver.safe_tap(btn):
            return False
        self.driver.sleep(1.8)
        self._dismiss_play_sheet()
        sheet_els = filter_app_elements(self.screen.elements())
        box = (
            next((e for e in sheet_els if e.enabled and e.resource_id.endswith(":id/erj")), None)
            or find(sheet_els, "Add comment")
            or find(sheet_els, "comment")
        )
        erjs = []
        if box is not None:
            self.driver.safe_tap(box)
            self.driver.sleep(1.0)
            self._dismiss_play_sheet()
            open_els = filter_app_elements(self.screen.elements())
            erjs = [e for e in open_els if e.enabled and e.clickable and (e.resource_id.endswith(":id/erj") or e.says("Add comment"))]
            if len(erjs) > 1:
                self.driver.safe_tap(erjs[-1])
                self.driver.sleep(0.4)
        if len(erjs) >= 2 and not hasattr(self.screen, "state"):
            self.screen.type_text(text, index=1)
        else:
            self.screen.set_text(text)
        self.driver.sleep(0.8)
        after = filter_app_elements(self.screen.elements())
        d9a_enabled = any(e.enabled and e.resource_id.endswith(":id/d9a") for e in after)
        if not d9a_enabled and any(e.resource_id.endswith(":id/qtd") for e in after):
            self.screen.press_back()
            self.driver.sleep(0.6)
            after = filter_app_elements(self.screen.elements())
        send = (
            find_exact(after, "Send")
            or find_exact(after, "Post")
            or find(after, "Send")
            or next(
                (
                    e
                    for e in after
                    if e.enabled and e.clickable and e.resource_id.endswith((":id/d9a", ":id/ev7"))
                ),
                None,
            )
        )
        if send is None:
            self._return_to_foryou()
            return False
        self.driver.safe_tap(send)
        self.driver.sleep(2.0)
        posted = comment_appears_in_sheet(self.screen.elements(), text, self.screen.size()[1])
        self._return_to_foryou()
        return posted

    @staticmethod
    def _find_profile_follow_state_btn(els: list[Element], labels: tuple[str, ...]) -> Element | None:
        """Find a real clickable profile Follow/Following/Message action button (never stat counters like :id/tf5)."""
        wanted = {lbl.casefold() for lbl in labels}
        for e in els:
            if not e.enabled or not e.clickable:
                continue
            if (e.resource_id or "").lower().endswith((":id/tf5", ":id/tf6")):
                continue
            for raw in (e.text, e.desc):
                val = (raw or "").strip().casefold()
                if val in wanted:
                    return e
        return None

    def _profile_matches_expected_creator(self, p_els: list[Element], expected_creator: str) -> bool:
        """Fail-closed check that an opened TikTok profile belongs to ``expected_creator`` (and not own account)."""
        want = norm_handle(expected_creator)
        if not want:
            return True
        own = set(self.spec.own_handles or ())
        if self.spec.account_handle:
            own.add(self.spec.account_handle)
        if getattr(self.driver, "handle", None):
            own.add(self.driver.handle)
        if is_own_account(want, own):
            return False
        _, height = self.screen.size()
        header_els = [e for e in p_els if e.bounds[1] < height * 0.55]
        header_handles: set[str] = set()
        for e in header_els:
            for raw in (e.text, e.desc):
                txt = (raw or "").strip()
                if not txt:
                    continue
                if txt.startswith("@") or (e.resource_id or "").lower().endswith((":id/user_id", ":id/title")):
                    nh = norm_handle(txt)
                    if nh:
                        header_handles.add(nh)
        if any(is_own_account(h, own) for h in header_handles):
            return False
        if header_handles:
            return any(handles_equal(h, want) for h in header_handles)
        # Fallback: match exact normalized display name in top header if @handle not exposed.
        want_cf = expected_creator.strip().lstrip("@").casefold()
        return any(
            (e.text or e.desc or "").strip().lstrip("@").casefold() == want_cf
            for e in header_els
            if (e.text or e.desc)
        )

    def _follow_creator(self, els: list[Element], width: int, *, expected_creator: str = "") -> bool:
        avatar = next(
            (e for e in els if e.enabled and e.bounds[0] >= width * 0.72 and " profile" in (e.desc or "").lower()),
            None,
        )
        if avatar is None or not self.driver.safe_tap(avatar):
            return False
        fatal_stop = False
        try:
            clock = self.driver.clock
            deadline = clock() + 10.0
            while clock() < deadline:
                rem = self.driver._remaining_window_s()
                if rem is not None and rem <= 0.0:
                    raise SessionCutoff("window_cutoff", "warmup deadline reached while opening profile to follow")
                raw_p = self.screen.elements()
                self.driver.check_environment(raw_p)
                p_els = filter_app_elements(raw_p)
                if PROFILE.matches(p_els) or self._find_profile_follow_state_btn(p_els, ("Follow", "Follow back")) is not None:
                    break
                self.driver.sleep(1.0)
            raw_p = self.screen.elements()
            self.driver.check_environment(raw_p)
            p_els = filter_app_elements(raw_p)
            if expected_creator and not self._profile_matches_expected_creator(p_els, expected_creator):
                return False
            if self._find_profile_follow_state_btn(p_els, ("Following", "Friends", "Requested")):
                return False
            btn = self._find_profile_follow_state_btn(p_els, ("Follow", "Follow back"))
            if btn is None or not self.driver.safe_tap(btn):
                return False
            self.driver.sleep(1.5)
            raw_after = self.screen.elements()
            self.driver.check_environment(raw_after)
            after = filter_app_elements(raw_after)
            return bool(self._find_profile_follow_state_btn(after, ("Following", "Friends", "Requested", "Message")))
        except BaseException as exc:
            if _is_fatal_stop(exc):
                fatal_stop = True
            raise
        finally:
            if not fatal_stop:
                self._return_to_foryou()

    _META_NON_CAPTION_IDS = (
        ":id/title",
        ":id/tv_upvote",
        ":id/dvc",
        ":id/po6",
        ":id/tv_label",
        ":id/p54",
        ":id/text",
        ":id/ptm",
        ":id/psc",
        ":id/vp6",
        ":id/be2",
        ":id/be3",
        ":id/be4",
        ":id/beg",
        ":id/bcu",
        ":id/bds",
        ":id/bba",
        ":id/slf",
        ":id/sld",
        ":id/skw",
        ":id/jc4",
        ":id/jc2",
        ":id/elt",
        ":id/els",
    )
    _META_IGNORE_TEXT = frozenset(
        {
            "follow",
            "following",
            "photo",
            "text",
            "offline video",
            "repost to followers",
            "full screen",
            "try tiktok template",
        }
    )

    def _extract_meta(self, els: list[Element]) -> tuple[str, str]:
        width, height = self.screen.size()
        creator = next((e.text.strip() for e in els
                        if e.resource_id.endswith(":id/title") and e.text.strip()), "")
        desc_parts: list[str] = []
        fallback_parts: list[str] = []
        for e in els:
            d = (e.desc or "").strip()
            t = (e.text or "").strip()
            if not creator and d.lower().endswith(" profile"):
                creator = d[: -len(" profile")].strip()
            if e.resource_id.endswith(":id/desc") and (t or d):
                desc_parts.append(t or d)
            elif (
                t
                and not e.resource_id.endswith(TikTokWarmup._META_NON_CAPTION_IDS)
                and e.bounds[0] < width * 0.78
                and height * 0.68 <= e.bounds[1] <= height * 0.85
                and not e.says("Follow")
                and t.casefold() not in TikTokWarmup._META_IGNORE_TEXT
                and not t.casefold().endswith(" reposted")
                and t != creator
            ):
                fallback_parts.append(t)
        caption_parts = desc_parts if desc_parts else fallback_parts
        return creator, " ".join(caption_parts).strip()

    _AD_OR_LIVE_RE = re.compile(
        r"\b(?:tap to watch live|live now|sponsored|shop now|learn more|suggested promotion|sample of a suggested)\b"
    )

    @classmethod
    def _is_ad_or_live(cls, els: list[Element]) -> bool:
        app = filter_app_elements(els)
        if cls._tiktok_live_kind(app):
            return True
        if any(
            not e.resource_id.endswith((":id/title", ":id/desc"))
            and (e.text or "").strip().casefold() in {"ad", "sponsored", "promoted"}
            for e in app
        ):
            return True
        words = " ".join(f"{e.text} {e.desc}".lower() for e in app if not e.resource_id.endswith((":id/title", ":id/desc")))
        return bool(cls._AD_OR_LIVE_RE.search(words))

"""Native Android TikTok warmup flow (musically / trill) reusing Humanizer."""

from __future__ import annotations

import logging
import re
import time
from typing import Any

from ..errors import AbortPost, NeedsHuman, NonRecoverableStop
from ..journal import Journal
from ..post.tiktok import HOME, PLAY_PACKAGE, PROFILE, TikTokPoster, _dismiss_control, _says_play_sheet, check_handle, tiktok_package
from ..ui import Element, ScreenTimeout, find, find_exact
from .base import (
    SessionCutoff,
    WarmupResult,
    WarmupSessionDriver,
    comment_appears_in_sheet,
    filter_app_elements,
    is_already_liked,
    load_liked_hints,
)
from .plan import (
    AVG_FEED_ITEM_S,
    action_probability,
    evaluate_fyp_niche_ratio,
    evaluate_like_stick,
    is_own_account,
    likes_owed,
    niche_match,
    norm_handle,
    off_niche_quota,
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
from .seed_steer import (
    MAX_SEED_PHASE_S,
    SeedTarget,
    find_profile_follow_button,
    find_with_ocr_fallback,
    handles_equal,
    live_search_allowed,
    note_live_search,
    pick_seed_targets,
    strip_bidi,
)

log = logging.getLogger("robotapp")

_MAX_ITERS = 80


class TikTokWarmup:
    """Native TikTok warmup: handle verify -> search steer -> For You watch & light engagement."""

    def __init__(self, driver: WarmupSessionDriver, journal: Journal | None = None) -> None:
        self.driver = driver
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
        try:
            self.driver.emit({"t": "step", "job": spec.job_id, "name": "open app", "platform": "tiktok"})
            self.poster._open()
            self._dismiss_play_sheet()
            self.driver.check_environment(self.screen.elements())

            self.driver.emit({"t": "step", "job": spec.job_id, "name": "check handle", "platform": "tiktok"})
            try:
                handle = self.poster._handle(spec.account_handle)
                if spec.account_handle:
                    check_handle(handle, spec.account_handle, strict=(spec.user == 0))
            except AbortPost as exc:
                raise NonRecoverableStop(str(exc), scope="brand", kind="logged_out") from exc
            finally:
                self._return_to_foryou()
            self.driver.handle = handle

            if "like_stick_check" in (spec.gates or ()):
                self._check_like_stick()

            if (spec.profile_setup or {}).get("enabled"):
                pre_s = 5.0 if spec.test_mode else self.driver.rng.uniform(20.0, 40.0)
                total_w = float(spec.targets.get("watch_time_s") or 0)
                if total_w > 0:
                    self.driver.watch_slice_loop(min(pre_s, total_w))
                    self.driver.videos_seen += 1
                setup_tiktok_profile(self.driver, self.poster)
                self._return_to_foryou()

            self._seed_used_handles: set[str] = set()
            if hasattr(self.screen, "state"):
                if spec.anchor_query or spec.search_queries:
                    query = spec.anchor_query or spec.search_queries[0]
                    self._search_steer(query, off_niche=False)
            else:
                self._run_seed_phase()

            self._feed_loop()
            return self.driver.build_result("done")
        except SessionCutoff as stop:
            log.info("tiktok warmup ended early (%s): %s", stop.reason_code, stop)
            return self.driver.build_result("partial", reason=str(stop), reason_code=stop.reason_code)
        except NeedsHuman:
            raise
        except Exception as exc:  # noqa: BLE001
            log.warning("tiktok warmup failed: %s", exc)
            self.driver.shot("failed")
            return self.driver.build_result("failed", reason=str(exc))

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
        try:
            if self.poster._tap_nav("Profile"):
                self.driver.sleep(1.5)
                p_els = filter_app_elements(self.screen.elements())
                liked_tab = (
                    next(
                        (
                            e for e in p_els
                            if e.enabled
                            and any(k in f"{e.text} {e.desc}".lower() for k in ("liked videos", "liked", "likes tab"))
                        ),
                        None,
                    )
                    or find(p_els, "Liked")
                )
                if liked_tab is not None:
                    self.driver.safe_tap(liked_tab)
                    self.driver.sleep(1.5)
                tab_els = filter_app_elements(self.screen.elements())
                liked_texts = [f"{e.text} {e.desc}".strip() for e in tab_els if (e.text or e.desc)]
        finally:
            self._return_to_foryou()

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
                log.info("tiktok warmup: search button not found; skipping search")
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
            if (
                not hasattr(self.screen, "state")
                and callable(getattr(self.phone, "shell", None))
                and re.fullmatch(r"[A-Za-z0-9._\-\s]+", query or "")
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

    def _run_seed_phase(self) -> bool:
        seed_start = self.driver.clock()
        seed_deadline = seed_start + MAX_SEED_PHASE_S
        targets = pick_seed_targets(
            self.driver.brand_ref(),
            "tiktok",
            spec_queries=self.spec.search_queries or ([self.spec.anchor_query] if self.spec.anchor_query else ()),
            used_handles=self._seed_used_handles,
        )
        if not targets and (self.spec.anchor_query or self.spec.search_queries):
            q = (self.spec.anchor_query or self.spec.search_queries[0]).strip()
            targets = [SeedTarget(query=q, handle="", role="spec")]
        seeded_handles: list[str] = []
        for target in targets:
            if self.driver.clock() >= seed_deadline:
                break
            ok = self._seed_creator(target, seed_deadline_t=seed_deadline)
            if ok:
                if target.handle:
                    self._seed_used_handles.add(target.handle)
                    seeded_handles.append(target.handle)
                break
        seed_phase_s = round(max(0.0, self.driver.clock() - seed_start), 2)
        self.driver.emit(
            {
                "t": "seed_phase_done",
                "app": "tiktok",
                "ok": bool(seeded_handles),
                "seeded_handles": seeded_handles,
                "seed_phase_s": seed_phase_s,
            }
        )
        return bool(seeded_handles)

    def _tap_user_row(self, row: Element, width: int) -> None:
        tap_xy = getattr(self.screen, "tap_xy", None)
        if callable(tap_xy):
            tap_x = min(int(width * 0.42), row.bounds[0] + max(40, int((row.bounds[2] - row.bounds[0]) * 0.35)))
            tap_y = (row.bounds[1] + row.bounds[3]) // 2
            tap_xy(tap_x, tap_y)
        else:
            self.driver.safe_tap(row)

    def _verify_creator_profile_handle(self, expected_handle: str) -> str:
        _, height = self.screen.size()

        def _find_handle(els: list[Element]) -> str | None:
            ta5 = next((e for e in els if e.resource_id.endswith(":id/ta5") and strip_bidi(e.text).startswith("@")), None)
            if ta5 is not None:
                return strip_bidi(ta5.text)
            at_el = next((e for e in els if e.bounds[1] < height * 0.40 and strip_bidi(e.text or e.desc).startswith("@")), None)
            if at_el is not None:
                return strip_bidi(at_el.text or at_el.desc)
            return None

        found, _, _ = find_with_ocr_fallback(self.screen, _find_handle, filter_fn=filter_app_elements)
        return found or ("" if expected_handle else "")

    def _seed_creator(self, target: SeedTarget, *, seed_deadline_t: float) -> bool:
        self.driver.emit({"t": "step", "job": self.spec.job_id, "name": "search", "query": target.query})
        allowed, why = live_search_allowed(self.phone, "tiktok")
        if not allowed:
            log.info("tiktok seed search skipped by budget (%s)", why)
            return False

        res_els = self._enter_search_and_submit(target.query)
        if res_els is None:
            note_live_search(self.phone, "tiktok", target.query, ok=False)
            self.driver.emit_search(target.query, ok=False, off_niche=False)
            return False
        note_live_search(self.phone, "tiktok", target.query, ok=True)

        width, height = self.screen.size()
        users_tab = next(
            (e for e in res_els if e.enabled and e.bounds[1] < height * 0.32 and e.says("Users")),
            None,
        )
        if users_tab is None:
            users_tab, res_els, _ = find_with_ocr_fallback(
                self.screen,
                lambda f_els: next((e for e in f_els if e.enabled and e.bounds[1] < height * 0.32 and e.says("Users")), None),
                filter_fn=filter_app_elements,
            )
        if users_tab is None:
            return self._watch_search_videos(target.query, res_els, off_niche=False, max_videos=None)

        if not self.driver.safe_tap(users_tab):
            self._return_to_foryou()
            return False
        self.driver.sleep(2.0)

        opened_ok = False
        for scroll_try in range(3):
            u_els = filter_app_elements(self.screen.elements())
            user_labels = [
                e for e in u_els
                if e.resource_id.endswith(":id/tv_username") and height * 0.16 < e.bounds[1] < height * 0.88
            ]
            cand: Element | None = None
            if target.handle:
                cand = next((e for e in user_labels if handles_equal(e.text, target.handle)), None)
            elif user_labels:
                cand = sorted(user_labels, key=lambda e: e.bounds[1])[0]

            if cand is None and not target.handle:
                rows = [
                    e for e in u_els
                    if e.enabled and e.clickable and height * 0.16 < e.bounds[1] < height * 0.85
                    and e.area >= (width * height) * 0.03 and not e.says("Follow") and not e.resource_id.endswith(":id/ufr")
                ]
                cand = sorted(rows, key=lambda e: e.bounds[1])[0] if rows else None

            if cand is not None:
                self._tap_user_row(cand, width)
                self.driver.sleep(2.2)
                actual = self._verify_creator_profile_handle(target.handle)
                if target.handle and not handles_equal(actual, target.handle):
                    log.warning("tiktok seed: wrong profile %r (expected %r); backing out", actual, target.handle)
                    self.driver.emit({"t": "seed_profile", "app": "tiktok", "expected": target.handle, "actual": actual, "ok": False, "wrong_profile": True})
                    self.screen.press_back()
                    self.driver.sleep(1.2)
                    break
                self.driver.emit({"t": "seed_profile", "app": "tiktok", "expected": target.handle, "actual": actual, "ok": True, "wrong_profile": False})
                opened_ok = True
                break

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

        if not opened_ok:
            self.driver.emit_search(target.query, ok=False, off_niche=False)
            self._return_to_foryou()
            return False

        self.driver.emit_search(target.query, ok=True, off_niche=False)
        cp_els = filter_app_elements(self.screen.elements())
        vtab = next((e for e in cp_els if e.enabled and e.says("Videos") and height * 0.35 <= e.bounds[1] <= height * 0.65), None)
        if vtab is not None and not vtab.selected:
            self.driver.safe_tap(vtab)
            self.driver.sleep(1.5)
            cp_els = filter_app_elements(self.screen.elements())

        tiles = sorted(
            [
                e for e in cp_els
                if e.enabled and e.clickable and e.bounds[1] > height * 0.40
                and e.area >= (width * height) * 0.03 and not e.resource_id.endswith(":id/lrm")
            ],
            key=lambda e: (e.bounds[1], e.bounds[0]),
        )
        if not tiles or not self.driver.safe_tap(tiles[0]):
            self._return_to_foryou()
            return False
        self.driver.sleep(2.0)

        target_watch_s = float(self.spec.targets.get("watch_time_s") or 0)
        want_count = 1 if self.spec.test_mode else self.driver.rng.randint(3, 4)
        watched_full = 0
        for idx in range(want_count):
            if self.driver.clock() >= seed_deadline_t or (target_watch_s > 0 and self.driver.watch_s >= target_watch_s):
                break
            cur = filter_app_elements(self.screen.elements())
            self.driver.check_environment(cur)
            dur, _ = plan_short_watch_s(
                self.driver.human,
                is_niche=True,
                off_niche_owed=0,
                skipped_prev=False,
                skips_so_far=0,
                seen_so_far=idx,
                test_mode=self.spec.test_mode,
            )
            rem_seed = max(4.0, seed_deadline_t - self.driver.clock())
            watch_s = min(dur, rem_seed)
            self.driver.begin_item("niche", est_len_s=dur, len_src="seed")
            self.driver.watch_slice_loop(watch_s)
            self.driver.videos_seen += 1
            watched_full += 1
            self.driver.emit(
                {
                    "t": "seed_watch",
                    "app": "tiktok",
                    "handle": target.handle,
                    "kind": "video",
                    "watch_s": round(watch_s, 2),
                }
            )
            if idx + 1 < want_count and self.driver.clock() < seed_deadline_t:
                self.driver.swipe_next_feed_item()

        if watched_full >= 1 and self.spec.day_index > 1 and self.driver.remaining("follows") > 0 and self.driver.can_write("follow"):
            self.screen.press_back()
            self.driver.sleep(1.2)
            p_els = filter_app_elements(self.screen.elements())
            follow_btn, already = find_profile_follow_button(p_els, platform="tiktok")
            handle_key = norm_handle(target.handle)
            if not already and follow_btn is not None and handle_key and not self.driver.has_engaged("follow", f"handle:@{handle_key}"):
                if self.driver.safe_tap(follow_btn):
                    self.driver.sleep(1.2)
                    self.driver.emit_engagement(
                        "follow",
                        f"handle:@{handle_key}",
                        target_kind="channel",
                        author_handle=handle_key,
                    )
        self.driver.end_item()
        self._return_to_foryou()
        return True

    def _search_steer(self, query: str, *, off_niche: bool = False, max_videos: int | None = None) -> None:
        self.driver.emit({"t": "step", "job": self.spec.job_id, "name": "search", "query": query})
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
        tiles: list[Element] = []
        for attempt in range(3):
            if attempt > 0:
                res_els = filter_app_elements(self.screen.elements())
            videos_tab = find_exact(res_els, "Videos")
            if videos_tab is not None:
                self.driver.safe_tap(videos_tab)
                self.driver.sleep(2.0)
                res_els = filter_app_elements(self.screen.elements())
            tiles = sorted(
                [
                    e for e in res_els
                    if e.enabled and e.clickable and e.bounds[1] > height * 0.22 and e.area >= (width * height) * 0.03
                ],
                key=lambda e: (e.bounds[1], e.bounds[0]),
            )
            if tiles:
                break
            if attempt < 2:
                self.driver.sleep(1.5)
                self._dismiss_overlays()
        if not tiles:
            self.driver.emit_search(query, ok=False, off_niche=off_niche)
            self._return_to_foryou()
            return False
        self.driver.safe_tap(tiles[0])
        self.driver.sleep(2.0)
        self.driver.emit_search(query, ok=True, off_niche=off_niche)

        target_watch_s = float(self.spec.targets.get("watch_time_s") or 0)
        count = max_videos if max_videos is not None else (1 if self.spec.test_mode else self.driver.rng.randint(2, 3))
        for idx in range(count):
            cur = filter_app_elements(self.screen.elements())
            self.driver.check_environment(cur)
            dur, _ = plan_short_watch_s(
                self.driver.human,
                is_niche=not off_niche,
                off_niche_owed=1 if off_niche else 0,
                skipped_prev=False,
                skips_so_far=0,
                seen_so_far=idx,
                test_mode=self.spec.test_mode,
            )
            self.driver.watch_slice_loop(dur)
            self.driver.videos_seen += 1
            if off_niche:
                self.driver.off_niche_videos += 1
            else:
                after_els = filter_app_elements(self.screen.elements())
                creator, caption = self._extract_meta(after_els)
                combined = f"{creator} {caption}".strip()
                matched = bool(niche_match(combined, self.spec.niche_keywords))
                if (
                    not is_own_account(creator, self.spec.own_handles)
                    and (matched or not self.spec.niche_keywords)
                    and self.driver.watch_s >= self.spec.engage_after_s
                ):
                    tid = stable_target_id("tiktok", creator, caption or query)
                    if tid:
                        rem_s = max(1.0, (target_watch_s - self.driver.watch_s) / AVG_FEED_ITEM_S) if target_watch_s > self.driver.watch_s else max(1.0, float(count - idx))
                        self._maybe_engage(after_els, tid, creator, caption or query, rem_s)
            if idx + 1 < count:
                self.driver.swipe_next_feed_item()
        self._return_to_foryou()
        return True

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

    def _feed_loop(self) -> None:
        target_watch_s = float(self.spec.targets.get("watch_time_s") or 0)
        if target_watch_s <= 0:
            return
        off_quota = max(int(self.spec.targets.get("off_niche") or 0), off_niche_quota(self.spec.day_index, self.driver.rng, self.spec.test_mode))
        skip_streak = 0
        off_searched = False
        off_streak = 0
        re_searches = 0
        queries = [q for q in self.spec.search_queries if q.strip()]
        re_q_idx = 1 if len(queries) > 1 else 0
        seen_fyp_texts: list[str] = []
        seen_feed_keys: set[str] = set()

        for _ in range(_MAX_ITERS):
            if self.driver.watch_s >= target_watch_s:
                break
            els = self.screen.elements()
            self.driver.check_environment(els)
            if not self._on_foryou(els):
                self._return_to_foryou()
                els = self.screen.elements()

            app_els = filter_app_elements(els)
            creator, caption = self._extract_meta(app_els)
            combined = f"{creator} {caption}".strip()
            if combined:
                seen_fyp_texts.append(combined)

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

            if is_own_account(creator, self.spec.own_handles):
                log.info("tiktok warmup: skipping own account @%s", norm_handle(creator))
                self.driver.swipe_next_feed_item()
                continue

            off_owed = max(0, off_quota - self.driver.off_niche_videos)
            kind = self.driver.clip_kind(combined, off_owed=off_owed)
            matched = kind == "niche"
            off_item = kind in ("off", "owed")
            item = self.driver.begin_item(kind, texts=[f"{e.text} {e.desc}" for e in app_els])
            plan = plan_item_watch(
                self.driver.rng, kind=kind, est_len_s=item["est_len_s"], skip_streak=skip_streak,
                test_mode=self.spec.test_mode,
            )
            item["mode"] = plan.mode
            watch_s, is_skip = plan.watch_s, plan.is_skip
            rem_session = max(1.0, target_watch_s - self.driver.watch_s)
            watch_s = min(watch_s, rem_session) if self.spec.test_mode else watch_s

            self.driver.watch_slice_loop(watch_s)
            self.driver.videos_seen += 1
            if off_item:
                self.driver.off_niche_videos += 1
                off_streak += 1
            elif matched:
                off_streak = 0
            skip_streak = skip_streak + 1 if is_skip else 0

            fresh_els = filter_app_elements(self.screen.elements())
            f_creator, f_caption = self._extract_meta(fresh_els)
            creator = f_creator or creator
            caption = f_caption or caption
            combined = f"{creator} {caption}".strip()
            feed_key = f"{norm_handle(creator)}|{' '.join(caption.lower().split())}"
            if combined and feed_key not in seen_feed_keys:
                seen_feed_keys.add(feed_key)
                self.driver.emit(
                    {
                        "t": "feed_item",
                        "app": "tiktok",
                        "creator": creator,
                        "caption": caption,
                        "after_seed": bool(self._seed_used_handles),
                    }
                )
            matched = self.driver.is_niche_text(combined)
            if not is_skip and (matched or not self.spec.niche_keywords) and self.driver.watch_s >= self.spec.engage_after_s:
                tid = stable_target_id("tiktok", creator, caption)
                if tid:
                    self._maybe_engage(
                        fresh_els,
                        tid,
                        creator,
                        caption,
                        max(1.0, (target_watch_s - self.driver.watch_s) / AVG_FEED_ITEM_S),
                    )

            if off_streak >= 5 and re_searches < 2 and queries and self.driver.watch_s < target_watch_s:
                re_searches += 1
                off_streak = 0
                if hasattr(self.screen, "state"):
                    re_q = queries[re_q_idx % len(queries)]
                    re_q_idx += 1
                    self._search_steer(re_q, off_niche=False, max_videos=1 if self.spec.test_mode else 2)
                else:
                    allowed, _why = live_search_allowed(self.phone, "tiktok")
                    if allowed:
                        extra_targets = pick_seed_targets(
                            self.driver.brand_ref(),
                            "tiktok",
                            spec_queries=queries,
                            used_handles=self._seed_used_handles,
                        )
                        if extra_targets:
                            t_re = extra_targets[0]
                            if self._seed_creator(t_re, seed_deadline_t=self.driver.clock() + MAX_SEED_PHASE_S) and t_re.handle:
                                self._seed_used_handles.add(t_re.handle)
                        else:
                            re_q = queries[re_q_idx % len(queries)]
                            re_q_idx += 1
                            self._search_steer(re_q, off_niche=False, max_videos=1 if self.spec.test_mode else 2)
                continue

            if not off_searched and off_quota > 0:
                shortfall = off_niche_shortfall(off_quota, self.driver.off_niche_videos, self.driver.watch_s, target_watch_s)
                if shortfall > 0:
                    off_searched = True
                    q = pick_off_niche_query(self.driver.rng, self.spec.niche_keywords, self.spec.off_niche_queries)
                    self._search_steer(q, off_niche=True, max_videos=min(2, shortfall))
                    continue

            if self.driver.watch_s < target_watch_s:
                if not self.driver.maybe_scroll_back():
                    self.driver.swipe_next_feed_item()

        fyp_eval = evaluate_fyp_niche_ratio(seen_fyp_texts, self.spec.niche_keywords, min_ratio=0.60)
        self.driver.fyp_niche_ratio = float(fyp_eval["ratio"])
        self.driver.fyp_gate_passed = bool(fyp_eval["ok"])
        if "fyp_niche_min_60pct" in (self.spec.gates or ()) or seen_fyp_texts:
            self.driver.emit({"t": "gate", "name": "fyp_niche_min_60pct", **fyp_eval})

    def _maybe_engage(self, els: list[Element], tid: str, creator: str, caption: str, est_left: float) -> None:
        if not tid:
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
                int(self.spec.targets.get("likes") or 0),
                self.driver.likes,
                int(self.spec.targets.get("saves") or 0),
                self.driver.saves,
            )
            if l_owed > 0 and not self.driver.has_engaged("like", tid):
                if self.driver.rng.random() < action_probability(l_owed, est_left, self.spec.test_mode):
                    like_btn = self._find_rail_button(cur, width, ("liked", "unlike", "remove like", "like video", "like"))
                    if like_btn is not None:
                        if is_already_liked(like_btn):
                            self.driver.emit_engagement("like", tid, author_handle=norm_handle(creator), backfill=True)
                            state["liked_here"] = True
                        elif self.driver.can_write("like") and self.driver.safe_tap(like_btn):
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
                    if self._follow_creator(cur, width):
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

    def _follow_creator(self, els: list[Element], width: int) -> bool:
        avatar = next(
            (e for e in els if e.enabled and e.bounds[0] >= width * 0.72 and " profile" in (e.desc or "").lower()),
            None,
        )
        if avatar is None or not self.driver.safe_tap(avatar):
            return False
        try:
            deadline = time.monotonic() + 10.0
            while time.monotonic() < deadline:
                p_els = filter_app_elements(self.screen.elements())
                if PROFILE.matches(p_els) or find_exact(p_els, "Follow") is not None:
                    break
                self.driver.sleep(1.0)
            p_els = filter_app_elements(self.screen.elements())
            if find_exact(p_els, "Following") or find_exact(p_els, "Friends") or find_exact(p_els, "Requested"):
                return False
            btn = find_exact(p_els, "Follow") or find_exact(p_els, "Follow back")
            if btn is None or not self.driver.safe_tap(btn):
                return False
            self.driver.sleep(1.5)
            after = filter_app_elements(self.screen.elements())
            return bool(find_exact(after, "Following") or find_exact(after, "Friends") or find_exact(after, "Message"))
        finally:
            self._return_to_foryou()

    def _extract_meta(self, els: list[Element]) -> tuple[str, str]:
        width, height = self.screen.size()
        creator = ""
        caption_parts: list[str] = []
        for e in els:
            d = (e.desc or "").strip()
            t = (e.text or "").strip()
            if not creator and d.lower().endswith(" profile"):
                creator = d[: -len(" profile")].strip()
            if e.resource_id.endswith(":id/title") and t and not creator:
                creator = t
            if e.resource_id.endswith(":id/desc") and (t or d):
                caption_parts.append(t or d)
            elif (
                t
                and e.bounds[0] < width * 0.78
                and height * 0.68 <= e.bounds[1] <= height * 0.85
                and not e.says("Follow")
            ):
                caption_parts.append(t)
        return creator, " ".join(caption_parts).strip()

    @classmethod
    def _is_ad_or_live(cls, els: list[Element]) -> bool:
        app = filter_app_elements(els)
        if cls._tiktok_live_kind(app):
            return True
        words = " ".join(f"{e.text} {e.desc}".lower() for e in app if not e.resource_id.endswith((":id/title", ":id/desc")))
        return any(m in words for m in ("tap to watch live", "live now", "sponsored", "shop now", "learn more"))

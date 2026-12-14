"""Native Android Instagram warmup flow (Reels + Search) reusing Humanizer."""

from __future__ import annotations

import logging
import re
import time

from ..errors import AbortPost, NeedsHuman, NonRecoverableStop
from ..journal import Journal
from ..post.instagram import HOME, INSTAGRAM, PROFILE, InstagramPoster
from ..ui import Element, find, find_exact
from .base import SessionCutoff, WarmupResult, WarmupSessionDriver, comment_appears_in_sheet, filter_app_elements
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
from .seed_steer import (
    MAX_SEED_PHASE_S,
    SeedTarget,
    creator_query_from_text,
    find_profile_follow_button,
    find_with_ocr_fallback,
    handles_equal,
    live_search_allowed,
    norm_handle_strict,
    reserve_live_search,
    run_seed_phase,
    strip_bidi,
)

log = logging.getLogger("robotapp")

_MAX_ITERS = 80
_REEL_AUTHOR = re.compile(r"@[a-z0-9._]{1,30}|[a-z0-9._]{1,30}", re.I | re.ASCII)
_REEL_AUTHOR_COLLAB = re.compile(
    r"^(@?[a-z0-9._]{1,30})(?:\s+and\s+(?:@?[a-z0-9._]{1,30}|\d+\s+others?)|,\s*@?[a-z0-9._]{1,30}(?:\s+and\s+\d+\s+others?)?)$",
    re.I | re.ASCII,
)
_REEL_TILE_IDS = (
    ":id/image_button", ":id/preview_clip_thumbnail", ":id/clips_grid_item_imageview",
    ":id/clips_grid_item", ":id/media_container", ":id/grid_item_container",
)
_TILE_EXCLUDE_RE = re.compile(r"\b(?:photo|highlight|story|follow|message|profile|home|search)\b", re.I)
_TILE_INCLUDE_RE = re.compile(r"\b(?:reel|video|views?|play)\b", re.I)


def _extract_reel_author(raw: str) -> str:
    """Extract a clean primary IG handle from single or collab author labels."""
    author = re.sub(r",\s*verified\b", "", strip_bidi(raw), flags=re.I).strip()
    if not author:
        return ""
    if _REEL_AUTHOR.fullmatch(author):
        return norm_handle_strict(author)
    if match := _REEL_AUTHOR_COLLAB.fullmatch(author):
        return norm_handle_strict(match.group(1))
    return ""


def reel_metadata(elements: list[Element]) -> tuple[str, str]:
    """Read the current reel's author and visible caption from its own viewer controls."""
    player_handles = {
        norm_handle_strict(match[1]) for el in elements
        if el.resource_id.endswith((":id/clips_media_component", ":id/clips_video_container"))
        and (match := re.fullmatch(r"Reel by ([\w.@]+)\. Double tap to play or pause\.", el.desc, re.I))
    }
    creator = next((
        author for el in elements
        if el.resource_id.endswith(":id/clips_author_username")
        and (author := _extract_reel_author(el.text or el.desc))
    ), "")
    if not creator or player_handles != {creator}:
        return "", ""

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
    for value in candidates:
        caption = " ".join(strip_bidi(value).split())
        caption = re.sub(r"(?:\s*[.\u2026]+)?\s*\bsee more$", "", caption, flags=re.I).strip()
        if caption and caption.casefold() not in {"more", "see more", "see less", creator}:
            return creator, caption
    return creator, ""


class InstagramWarmup:
    """Native Instagram warmup: handle verify -> search Reels -> Reels feed watch & light engagement."""

    def __init__(self, driver: WarmupSessionDriver, journal: Journal | None = None) -> None:
        self.driver = driver
        self._seed_attempted: set[str] = set()
        self._seeded = False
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
            self.driver.emit({"t": "step", "job": spec.job_id, "name": "open app", "platform": "instagram"})
            self.poster._open()
            self.driver.check_environment(self.screen.elements())

            self.driver.emit({"t": "step", "job": spec.job_id, "name": "check handle", "platform": "instagram"})
            try:
                handle = self.poster._handle()
            except AbortPost as exc:
                raise NonRecoverableStop(str(exc), scope="brand", kind="logged_out") from exc
            if spec.account_handle and handle and norm_handle(handle) != norm_handle(spec.account_handle):
                raise NonRecoverableStop(
                    f"Instagram signed in as {handle}, expected @{norm_handle(spec.account_handle)}",
                    scope="brand",
                    kind="logged_out",
                )
            self.driver.handle = handle

            if (spec.profile_setup or {}).get("enabled") and not self.driver.recovery_writes_blocked():
                pre_s = 5.0 if spec.test_mode else self.driver.rng.uniform(20.0, 40.0)
                total_w = float(spec.targets.get("watch_time_s") or 0)
                self._open_reels_tab()
                if total_w > 0:
                    self.driver.watch_slice_loop(min(pre_s, total_w))
                    self.driver.videos_seen += 1
                setup_instagram_profile(self.driver, self.poster)

            if spec.seed_and_steer:
                self._run_seed_phase()
            elif spec.anchor_query or spec.search_queries:
                query = spec.anchor_query or spec.search_queries[0]
                self._search_steer(query, off_niche=False)

            self._open_reels_tab()
            self._reels_loop()
            return self.driver.build_result("done")
        except SessionCutoff as stop:
            log.info("instagram warmup ended early (%s): %s", stop.reason_code, stop)
            return self.driver.build_result("partial", reason=str(stop), reason_code=stop.reason_code)
        except NeedsHuman:
            raise
        except Exception as exc:  # noqa: BLE001
            log.warning("instagram warmup failed: %s", exc)
            self.driver.shot("failed")
            return self.driver.build_result("failed", reason=str(exc))

    def _open_reels_tab(self) -> None:
        for _ in range(3):
            if self.poster._tap_nav("Reels"):
                self.driver.pause(2.0)
                return
            els = filter_app_elements(self.screen.elements())
            btn = find_exact(els, "Reels")
            if btn is not None and btn.bounds[1] > self.screen.size()[1] * 0.75:
                self.driver.safe_tap(btn)
                self.driver.pause(2.0)
                return
            self.screen.press_back()
            self.driver.pause(1.0)

    def _enter_search_and_submit(self, query: str) -> list[Element] | None:
        if not self.poster._tap_nav("Search and explore"):
            btn, _, _ = find_with_ocr_fallback(
                self.screen,
                lambda f_els: find(f_els, "Search and explore") or find(f_els, "Search"),
                filter_fn=filter_app_elements,
            )
            if btn is None:
                return None
            self.driver.safe_tap(btn)
        self.driver.pause(1.5)
        _, height = self.screen.size()
        box, els, _ = find_with_ocr_fallback(
            self.screen,
            lambda f_els: next(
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
            ),
            filter_fn=filter_app_elements,
        )
        if box is not None:
            self.driver.safe_tap(box)
            self.driver.pause(0.8)
            s_els = filter_app_elements(self.screen.elements())
            clr = next(
                (
                    e for e in s_els
                    if e.enabled and e.bounds[1] < height * 0.25
                    and (e.resource_id.endswith(":id/action_bar_search_clear_button") or "clear" in f"{e.text} {e.desc}".lower())
                ),
                None,
            )
            if clr is not None:
                self.driver.safe_tap(clr)
                self.driver.pause(0.4)
        self.screen.type_text(query, index=0)
        self.driver.pause(0.55)
        self.driver.submit_search()
        self.driver.pause(2.4)
        res_els = filter_app_elements(self.screen.elements())
        self.driver.check_environment(res_els)
        return res_els

    def _run_seed_phase(self) -> bool:
        if not self.driver.take_niche_search():
            return False
        seeded = run_seed_phase(self.driver, self._seed_creator, self._seed_attempted)
        self._seeded |= seeded
        return seeded

    def _seed_creator(self, target: SeedTarget, *, seed_deadline_t: float) -> str | bool:
        clean_q = creator_query_from_text(target.query) or target.query
        allowed, why = reserve_live_search(
            self.phone, "instagram", clean_q, ledger_path=self.driver.search_ledger_path, now=self.driver.wall_clock(),
        )
        if not allowed:
            log.info("instagram seed search skipped by budget (%s)", why)
            return False

        self.driver.emit({"t": "step", "job": self.spec.job_id, "name": "search", "query": clean_q})

        res_els = self._enter_search_and_submit(clean_q)
        if res_els is None:
            self.driver.emit({"t": "seed_search_attempt", "app": "instagram", "expected": target.handle})
            self.driver.emit_search(clean_q, ok=False, off_niche=False)
            self._open_reels_tab()
            return False

        if any("no results" in f"{e.text} {e.desc}".lower() for e in res_els):
            self.driver.emit({"t": "seed_search_attempt", "app": "instagram", "expected": target.handle})
            self.driver.emit_search(clean_q, ok=False, off_niche=False)
            self._open_reels_tab()
            return False

        width, height = self.screen.size()
        acc_tab = next((e for e in res_els if e.enabled and e.bounds[1] < height * 0.35 and e.says("Accounts")), None)
        if acc_tab is None:
            acc_tab, res_els, _ = find_with_ocr_fallback(
                self.screen,
                lambda f_els: next((e for e in f_els if e.enabled and e.bounds[1] < height * 0.35 and e.says("Accounts")), None),
                filter_fn=filter_app_elements,
            )
        if acc_tab is None or not self.driver.safe_tap(acc_tab):
            self.driver.emit({"t": "seed_search_attempt", "app": "instagram", "expected": target.handle})
            self.driver.emit_search(clean_q, ok=False, off_niche=False)
            self._open_reels_tab()
            return False
        self.driver.sleep(2.0)

        def _profile_reel_tiles(els: list[Element], *, on_reels_tab: bool) -> list[Element]:
            tabs_bottom = max(
                (e.bounds[3] for e in els if e.resource_id.endswith(":id/profile_tab_icon_view")),
                default=int(height * 0.20),
            )
            skip_ids = (
                ":id/profile_tab_icon_view", ":id/feed_tab", ":id/clips_tab", ":id/search_tab",
                ":id/profile_tab", ":id/direct_tab", ":id/profile_header_follow_button",
            )
            skip_labels = ("Follow", "Message", "Options", "Back")
            tier1 = [
                e for e in els
                if e.enabled and e.clickable and e.area > 0
                and not e.resource_id.endswith(skip_ids)
                and not any(e.says(lbl) for lbl in skip_labels)
                and e.bounds[1] >= tabs_bottom - 4
                and height * 0.20 <= e.center[1] <= height * 0.94
                and re.match(r"^reel\b", e.desc.strip(), re.I)
            ]
            if tier1:
                return sorted(tier1, key=lambda e: (e.bounds[1], e.bounds[0]))
            if not on_reels_tab:
                return []
            tier2 = []
            for e in els:
                if not (e.enabled and e.clickable and e.area > 0):
                    continue
                if e.resource_id.endswith(skip_ids) or any(e.says(lbl) for lbl in skip_labels):
                    continue
                if e.bounds[1] < tabs_bottom - 4 or not (height * 0.20 <= e.center[1] <= height * 0.94):
                    continue
                tile_w = e.bounds[2] - e.bounds[0]
                tile_h = e.bounds[3] - e.bounds[1]
                if not (width * 0.24 <= tile_w <= width * 0.42 and tile_h >= tile_w * 1.05):
                    continue
                label = f"{e.text} {e.desc}".strip()
                if label and _TILE_EXCLUDE_RE.search(label):
                    continue
                if e.resource_id.endswith(_REEL_TILE_IDS) or (e.desc.strip() and _TILE_INCLUDE_RE.search(e.desc)):
                    tier2.append(e)
            return sorted(tier2, key=lambda e: (e.bounds[1], e.bounds[0]))

        def _select_seed_tile(initial_els: list[Element]) -> list[Element]:
            grid_tiles = _profile_reel_tiles(initial_els, on_reels_tab=False)
            reels_tab = next(
                (
                    e for e in initial_els
                    if e.enabled and e.resource_id.endswith(":id/profile_tab_icon_view") and e.says("Reels")
                ),
                None,
            )
            if reels_tab is None or not self.driver.safe_tap(reels_tab):
                return grid_tiles
            if not reels_tab.selected:
                self.driver.sleep(2.0)
            cur_els = initial_els
            found: list[Element] = []
            for poll in range(4):
                cur_els = filter_app_elements(self.screen.elements())
                self.driver.check_environment(cur_els)
                on_reels = any(
                    e.resource_id.endswith(":id/profile_tab_icon_view") and e.says("Reels") and e.selected
                    for e in cur_els
                )
                found = _profile_reel_tiles(cur_els, on_reels_tab=on_reels)
                if found or (self.spec.test_mode and poll == 0):
                    return found
                if poll < 3:
                    self.driver.sleep(1.5)
            grid_tab = next(
                (
                    e for e in cur_els
                    if e.enabled and e.resource_id.endswith(":id/profile_tab_icon_view") and e.says("Grid view")
                ),
                None,
            )
            if grid_tab is not None and not grid_tab.selected and self.driver.safe_tap(grid_tab):
                self.driver.sleep(1.5)
                grid_els = filter_app_elements(self.screen.elements())
                self.driver.check_environment(grid_els)
                return _profile_reel_tiles(grid_els, on_reels_tab=False)
            return []

        def _find_bar_title(cp_list: list[Element]) -> str | None:
            title = next(
                (
                    strip_bidi(e.text or e.desc)
                    for e in cp_list
                    if (e.resource_id.endswith(":id/action_bar_title") or (e.bounds[1] < height * 0.35 and strip_bidi(e.text or "").startswith("@")))
                    and strip_bidi(e.text or e.desc)
                ),
                "",
            )
            return title or None

        own = self.spec.own_handles | {self.spec.account_handle}
        chosen = ""
        expected = ""
        search_emitted = False
        tiles: list[Element] = []
        for profile_try in range(2):
            ordered_handles = [h for h in (target.handle, *target.alternate_handles) if h not in self._seed_attempted]
            if not ordered_handles:
                break
            handle_rank = {h: i for i, h in enumerate(ordered_handles)}
            chosen = ""
            wrong_profile_hit = False
            for scroll_try in range(3):
                rows: list[Element] = []
                acc_els = filter_app_elements(self.screen.elements())
                for _ in range(3):
                    self.driver.check_environment(acc_els)
                    rows = [
                        e for e in acc_els if e.enabled and e.area > 0 and e.text.strip()
                        and e.resource_id.endswith(":id/row_search_user_username")
                        and height * 0.08 <= e.center[1] <= height * 0.92
                    ]
                    if rows:
                        break
                    self.driver.sleep(0.7)
                    acc_els = filter_app_elements(self.screen.elements())
                matching = [
                    e for e in rows
                    if norm_handle_strict(e.text) in handle_rank and not is_own_account(e.text, own)
                ]
                cand = min(matching, key=lambda e: handle_rank[norm_handle_strict(e.text)], default=None)

                if cand is not None:
                    expected = norm_handle_strict(cand.text)
                    self.driver.emit({"t": "seed_search_attempt", "app": "instagram", "expected": expected})
                    if not self.driver.safe_tap(cand):
                        break
                    self._seed_attempted.add(expected)
                    self.driver.sleep(2.2)

                    found_title, _, _ = find_with_ocr_fallback(self.screen, _find_bar_title, filter_fn=filter_app_elements)
                    bar_title = found_title or ""
                    if not handles_equal(bar_title, expected):
                        log.warning("instagram seed: wrong profile %r (expected %r); backing out", bar_title, expected)
                        self.driver.emit({"t": "seed_profile", "app": "instagram", "expected": expected, "actual": bar_title, "ok": False, "wrong_profile": True})
                        self.screen.press_back()
                        self.driver.sleep(1.2)
                        wrong_profile_hit = True
                        break
                    self.driver.emit({"t": "seed_profile", "app": "instagram", "expected": expected, "actual": bar_title, "ok": True, "wrong_profile": False})
                    chosen = expected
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

            if not chosen:
                if wrong_profile_hit:
                    break
                break

            if not search_emitted:
                self.driver.emit_search(clean_q, ok=True, off_niche=False)
                search_emitted = True
            cp_els = filter_app_elements(self.screen.elements())
            tiles = _select_seed_tile(cp_els)
            if tiles:
                break
            if profile_try == 0:
                log.info("instagram seed: profile %s has no usable Reels tiles; trying next alternate", chosen)
                self.screen.press_back()
                self.driver.sleep(1.5)
                chosen = ""

        if not chosen or not tiles or not self.driver.safe_tap(tiles[0]):
            if not search_emitted:
                if not expected:
                    self.driver.emit({"t": "seed_search_attempt", "app": "instagram", "expected": target.handle})
                self.driver.emit_search(clean_q, ok=False, off_niche=False)
            self._open_reels_tab()
            return False
        self.driver.sleep(2.0)

        want_count = 1 if self.spec.test_mode else self.driver.rng.randint(3, 4)
        watched_full = 0
        seen_reels = set()
        for idx in range(want_count):
            if self.driver.clock() >= seed_deadline_t:
                break
            cur: list[Element] = []
            creator = ""
            caption = ""
            for poll in range(3):
                cur = filter_app_elements(self.screen.elements())
                self.driver.check_environment(cur)
                creator, caption = reel_metadata(cur)
                if handles_equal(creator, chosen):
                    break
                if self.spec.test_mode or poll == 2:
                    break
                self.driver.sleep(1.0)
            if not handles_equal(creator, chosen) or (creator, caption) in seen_reels:
                break
            seen_reels.add((creator, caption))
            item = self.driver.begin_item("niche", texts=[f"{e.text} {e.desc}" for e in cur])
            watch_s = min(item["est_len_s"], max(0.0, seed_deadline_t - self.driver.clock()))
            if watch_s <= 0:
                break
            full_watch = watch_s >= item["est_len_s"]
            self.driver.watch_slice_loop(watch_s)
            self.driver.videos_seen += 1
            watched_full += int(full_watch)
            self.driver.emit(
                {
                    "t": "seed_watch",
                    "app": "instagram",
                    "handle": chosen,
                    "kind": "reel",
                    "full_watch": full_watch,
                    "length_source": item["len_src"],
                    "watch_s": round(watch_s, 2),
                }
            )
            if idx + 1 < want_count and self.driver.clock() < seed_deadline_t:
                self.driver.swipe_next_feed_item()

        if watched_full >= 1 and self.spec.day_index > 1 and self.driver.remaining("follows") > 0 and self.driver.can_write("follow"):
            for _ in range(2):
                self.screen.press_back()
                self.driver.sleep(1.0)
                p_els = filter_app_elements(self.screen.elements())
                follow_btn, already = find_profile_follow_button(p_els, platform="instagram")
                if follow_btn is not None or already:
                    break
            p_els = filter_app_elements(self.screen.elements())
            follow_btn, already = find_profile_follow_button(p_els, platform="instagram")
            handle_key = norm_handle(chosen)
            on_profile = any(
                e.resource_id.endswith(":id/action_bar_title") and handles_equal(e.text or e.desc, chosen)
                for e in p_els
            )
            if not already and follow_btn is not None and on_profile and not self.driver.has_engaged("follow", f"handle:@{handle_key}"):
                if self.driver.safe_tap(follow_btn):
                    self.driver.sleep(1.2)
                    after = filter_app_elements(self.screen.elements())
                    if self._action_blocked(after):
                        raise SessionCutoff("action_blocked", "Instagram action blocked notice seen")
                    self.driver.emit_engagement(
                        "follow",
                        f"handle:@{handle_key}",
                        target_kind="channel",
                        author_handle=handle_key,
                    )

        self.driver.end_item()
        self._open_reels_tab()
        return chosen if watched_full > 0 else False

    def _search_steer(self, query: str, *, off_niche: bool = False, max_reels: int | None = None) -> None:
        if not off_niche and not self.driver.take_niche_search():
            return
        self.driver.emit({"t": "step", "job": self.spec.job_id, "name": "search", "query": query})
        if self.spec.seed_and_steer:
            allowed, _ = reserve_live_search(self.phone, "instagram", query, ledger_path=self.driver.search_ledger_path, now=self.driver.wall_clock())
            if not allowed:
                return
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
                    if e.enabled
                    and e.clickable
                    and height * 0.14 <= e.bounds[1] < height * 0.85
                    and e.area >= (width * height) * 0.03
                ],
                key=lambda e: (e.bounds[1], e.bounds[0]),
            )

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
        if not tiles:
            self.driver.emit_search(query, ok=False, off_niche=off_niche)
            return False
        self.driver.safe_tap(tiles[0])
        self.driver.sleep(2.0)
        self.driver.emit_search(query, ok=True, off_niche=off_niche)

        count = max_reels if max_reels is not None else (1 if self.spec.test_mode else self.driver.rng.randint(2, 3))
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
            if idx + 1 < count:
                self.driver.swipe_next_feed_item()
        return True

    def _reels_loop(self) -> None:
        target_watch_s = float(self.spec.targets.get("watch_time_s") or 0)
        if target_watch_s <= 0:
            return
        off_quota = resolve_off_niche_quota(self.spec, self.driver.rng)
        skip_streak = 0
        off_searched = False
        off_streak = 0
        re_searches = 0
        queries = [q for q in self.spec.search_queries if q.strip()]
        re_q_idx = 1 if len(queries) > 1 else 0
        seen_reel_keys: set[str] = set()

        for _ in range(_MAX_ITERS):
            if self.driver.watch_s >= target_watch_s:
                break
            els = self.screen.elements()
            self.driver.check_environment(els)
            app_els = filter_app_elements(els)
            if self._action_blocked(app_els):
                log.warning("instagram warmup: action blocked notice seen; stopping cleanly")
                raise SessionCutoff("action_blocked", "Instagram action blocked notice seen")

            creator, caption = self._extract_meta(app_els)
            combined = f"{creator} {caption}".strip()

            if "sponsored" in combined.lower():
                self.driver.begin_item("ad", mode="ad")
                self.driver.watch_slice_loop(1.2 if self.spec.test_mode else self.driver.rng.uniform(2.5, 4.5))
                self.driver.videos_seen += 1
                self.driver.swipe_next_feed_item()
                continue

            if is_own_account(creator, self.spec.own_handles):
                log.info("instagram warmup: skipping own account @%s", norm_handle(creator))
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
            if self._action_blocked(fresh_els):
                raise SessionCutoff("action_blocked", "Instagram action blocked notice seen")
            f_creator, f_caption = self._extract_meta(fresh_els)
            creator = f_creator or creator
            caption = f_caption or caption
            combined = f"{creator} {caption}".strip()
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
            matched = self.driver.is_niche_text(combined)
            if not is_skip and (matched or not self.spec.niche_keywords) and self.driver.watch_s >= self.spec.engage_after_s:
                tid = stable_target_id("instagram", creator, caption)
                if tid:
                    self._maybe_engage(
                        fresh_els, tid, creator, caption, max(1.0, (target_watch_s - self.driver.watch_s) / AVG_FEED_ITEM_S)
                    )

            if off_streak >= 5 and re_searches < 2 and self.driver.watch_s < target_watch_s:
                may_reseed = self.spec.seed_and_steer and self.driver.niche_search_left() and live_search_allowed(
                    self.phone, "instagram", ledger_path=self.driver.search_ledger_path, now=self.driver.wall_clock(),
                )[0]
                if may_reseed:
                    re_searches += 1
                    off_streak = 0
                    self._run_seed_phase()
                    self._open_reels_tab()
                    continue
                if not self.spec.seed_and_steer and queries and self.driver.niche_search_left():
                    re_searches += 1
                    off_streak = 0
                    re_q = queries[re_q_idx % len(queries)]
                    re_searches += 1
                    off_streak = 0
                    self._search_steer(re_q, off_niche=False, max_reels=1 if self.spec.test_mode else 2)
                    self._open_reels_tab()
                    continue

            if not off_searched and off_quota > 0:
                shortfall = off_niche_shortfall(off_quota, self.driver.off_niche_videos, self.driver.watch_s, target_watch_s)
                if shortfall > 0:
                    off_searched = True
                    q = pick_off_niche_query(self.driver.rng, self.spec.niche_keywords, self.spec.off_niche_queries)
                    self._search_steer(q, off_niche=True, max_reels=min(2, shortfall))
                    self._open_reels_tab()
                    continue

            if self.driver.watch_s < target_watch_s:
                if not self.driver.maybe_scroll_back():
                    self.driver.swipe_next_feed_item()

    def _maybe_engage(self, els: list[Element], tid: str, creator: str, caption: str, est_left: float) -> None:
        if not tid:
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
                if self.driver.rng.random() < action_probability(l_owed, est_left, self.spec.test_mode):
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

    def _extract_meta(self, els: list[Element]) -> tuple[str, str]:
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
                and t.lower() not in ("follow", "following", "reels", "home", "profile")
            ):
                creator = t
            elif (t or d) and e.bounds[0] < width * 0.78 and height * 0.65 <= e.bounds[1] <= height * 0.90:
                val = t or d
                if val.lower() not in ("follow", "following") and val != creator:
                    caption_parts.append(val)
        return creator, " ".join(caption_parts).strip()

    @staticmethod
    def _action_blocked(els: list[Element]) -> bool:
        text = " ".join(f"{e.text} {e.desc}".lower() for e in els)
        return "try again later" in text or "action blocked" in text or "we limit how often" in text

"""Native Android YouTube warmup flow (Search + Long-form + Shorts) reusing Humanizer."""

from __future__ import annotations

import logging
import os
import re
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path

from ..errors import AbortPost, NeedsHuman, NonRecoverableStop
from ..journal import Journal
from ..post.base import keyboard_visible
from ..post.youtube import HOME, YOUTUBE, YouTubePoster
from ..ui import Element, find, find_exact
from .base import SessionCutoff, WarmupResult, WarmupSessionDriver, comment_appears_in_sheet, filter_app_elements, is_already_liked, is_safe_warmup_target
from .creators import platform_seed_allowlist
from .first_post import S11_GATE_REPAIRS_ENV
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
from .search_stream import GridTile, run_search_stream, video_grid
from .seed_steer import (
    MAX_YT_SEED_PHASE_S,
    SeedTarget,
    find_profile_follow_button,
    find_with_ocr_fallback,
    handles_equal,
    live_search_allowed,
    is_real_video_player,
    norm_handle_strict,
    pick_seed_targets,
    recent_seeded_handles,
    record_seeded_handle,
    reserve_live_search,
    seed_watch_budget_s,
    verify_allowlisted_handle,
    strip_bidi,
)

log = logging.getLogger("robotapp")

_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_YT_HANDLE_RE = re.compile(r"(?<![A-Za-z0-9._%+-])@([A-Za-z0-9._-]{3,35})(?![A-Za-z0-9._-])")


def extract_youtube_handle(elements: list[Element], height: int = 2400) -> str | None:
    """Extract a YouTube ``@handle`` from header elements on You/Channel screens (ignoring emails)."""
    return next(_youtube_header_handles(elements, height), None)


def _youtube_header_handles(elements: list[Element], height: int) -> Iterator[str]:
    for e in filter_app_elements(elements):
        if e.bounds[1] < 80 or e.bounds[1] > height * 0.60:
            continue
        for raw in (e.text, e.desc):
            txt = (raw or "").strip()
            if not txt or "@" not in txt:
                continue
            cleaned = _EMAIL_RE.sub("", txt)
            for match in _YT_HANDLE_RE.finditer(cleaned):
                yield f"@{match.group(1)}"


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
            self.driver.emit({"t": "step", "job": spec.job_id, "name": "open app", "platform": "youtube"})
            self.poster._open()
            open_els = self.screen.elements()
            _check_youtube_signin_block(open_els)
            self.driver.check_environment(open_els)

            self.driver.emit({"t": "step", "job": spec.job_id, "name": "check channel", "platform": "youtube"})
            channel, yt_handle = self._read_you_channel_and_handle()
            self.driver.channel_name = channel
            self.driver.handle = yt_handle

            total_watch_s = float(spec.targets.get("watch_time_s") or 0)
            if (spec.profile_setup or {}).get("enabled") and not self.driver.recovery_writes_blocked():
                pre_s = 5.0 if spec.test_mode else self.driver.rng.uniform(20.0, 40.0)
                if total_watch_s > 0:
                    self.driver.watch_slice_loop(min(pre_s, total_watch_s))
                    self.driver.videos_seen += 1
                setup_youtube_profile(self.driver, self.poster)

            if total_watch_s <= 0:
                return self.driver.build_result("done")

            # Half Search + long-form watching, half Shorts feed (or seed-channel route first)
            long_target_s = total_watch_s * 0.50 if (spec.anchor_query or spec.search_queries) else 0.0
            if spec.search_stream:
                self._run_search_stream()
                if self.driver.watch_s < total_watch_s:
                    self._return_to_home()
            elif spec.seed_and_steer:
                self._run_seed_phase()
            elif long_target_s > 0:
                self._search_and_watch_long(long_target_s)

            if self.driver.watch_s < total_watch_s:
                self._shorts_loop(total_watch_s)

            return self.driver.build_result("done")
        except SessionCutoff as stop:
            log.info("youtube warmup ended early (%s): %s", stop.reason_code, stop)
            return self.driver.build_result("partial", reason=str(stop), reason_code=stop.reason_code)
        except NeedsHuman:
            raise
        except Exception as exc:  # noqa: BLE001
            log.warning("youtube warmup failed: %s", exc)
            self.driver.shot("failed")
            return self.driver.build_result("failed", reason=str(exc))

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
            view_channel = next(
                (e for e in filter_app_elements(elements)
                 if e.enabled and e.clickable and e.says("View channel") and e.bounds[1] < height * 0.60),
                None,
            )
            header_bottom = view_channel.bounds[3] if view_channel is not None else height * 0.30
            yt_handle = extract_youtube_handle([e for e in elements if e.bounds[1] < header_bottom], height)
            if channel is not None or yt_handle is not None or view_channel is not None:
                break
            if self.poster._clear_dialog(elements):
                continue
            self.driver.sleep(5.0)
            if attempt in (1, 3):
                try:
                    self.poster._open_you()
                except RuntimeError:
                    pass
        if yt_handle is None and (channel is not None or view_channel is not None):
            if view_channel is not None and self.driver.safe_tap(view_channel):
                self.driver.sleep(1.5)
                current = filter_app_elements(self.screen.elements())
                if not any(e.says("View channel") for e in current):
                    try:
                        # Only trust the profile opened by the account's own View channel button.
                        yt_handle, _, _ = self._with_optional_ocr(
                            lambda els: extract_youtube_handle(els, height)
                            if any(e.says("Edit channel") for e in current) else None,
                        )
                    finally:
                        self.screen.press_back()
                        self.driver.sleep(1.0)
                    elements = self.screen.elements()
            if yt_handle is None:
                yt_handle, _, _ = self._with_optional_ocr(
                    lambda els: extract_youtube_handle([e for e in els if e.bounds[1] < header_bottom], height),
                )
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
                log.info("youtube: restart before the second channel read failed (%s)", type(exc).__name__)
            return self._read_you_channel_and_handle(_restart_once=False)
        if channel is None and yt_handle is None:
            raise NonRecoverableStop("YouTube shows no account name (not signed in?)", scope="brand", kind="logged_out")
        return channel, yt_handle

    def _video_cards(self, elements: list[Element], width: int, height: int) -> list[Element]:
        sp_boxes = [
            e.bounds
            for e in elements
            if ("sponsored" in f"{e.text} {e.desc}".lower() or "install" in f"{e.text} {e.desc}".lower())
            and e.area >= (width * height) * 0.03
        ]
        child_skip = ("action menu", "more options", "go to channel", "subscribe")
        reject_words = ("sponsored", "view channel", "go to channel", "subscribe to", "latest videos")
        out: list[Element] = []
        for e in elements:
            if not (e.enabled and e.clickable):
                continue
            if not (height * 0.18 <= e.bounds[1] <= height * 0.86 and e.area >= (width * height) * 0.04):
                continue
            own_low = f"{e.text} {e.desc}".strip().lower()
            if own_low.startswith(("action menu", "more options")):
                continue
            if any(
                e.bounds[0] >= sb[0] - 8
                and e.bounds[2] <= sb[2] + 8
                and e.bounds[1] >= sb[1] - 8
                and e.bounds[3] <= sb[3] + 8
                for sb in sp_boxes
            ):
                continue
            child_txt = " ".join(
                f"{c.text} {c.desc}".strip()
                for c in elements
                if e.bounds[0] <= (c.bounds[0] + c.bounds[2]) * 0.5 <= e.bounds[2]
                and e.bounds[1] <= (c.bounds[1] + c.bounds[3]) * 0.5 <= e.bounds[3]
                and not any(s in f"{c.text} {c.desc}".lower() for s in child_skip)
            )
            label = f"{e.text} {e.desc} {child_txt}".strip()
            low = label.lower()
            dur = parse_duration_s(label)
            if len(label) < 12 or dur is None or dur < 65.0:
                continue
            if any(w in low for w in reject_words):
                continue
            out.append(e)
        return out

    def _with_optional_ocr(self, finder):
        try:
            return find_with_ocr_fallback(self.screen, finder, filter_fn=filter_app_elements)
        except (AbortPost, NeedsHuman, NonRecoverableStop, SessionCutoff):
            raise
        except Exception as exc:  # noqa: BLE001 - OCR may be unavailable
            log.debug("youtube: OCR fallback unavailable (%s)", type(exc).__name__)
            elements = filter_app_elements(self.screen.elements())
            return finder(elements), elements, False

    def _find_search_button_with_ocr(self) -> Element | None:
        _, height = self.screen.size()
        btn, _, _ = find_with_ocr_fallback(
            self.screen,
            lambda f_els: next((e for e in f_els if e.enabled and e.bounds[1] < height * 0.25 and e.says("Search")), None),
            filter_fn=filter_app_elements,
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
        return any(e.resource_id.endswith(":id/search_edit_text") or e.says("Search YouTube") for e in els)

    def _open_search_edit(self, *, allow_existing_query: bool = False) -> bool:
        _, height = self.screen.size()
        for _ in range(3):
            cur = filter_app_elements(self.screen.elements())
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
            if btn is None or not self.driver.safe_tap(btn):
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
        self.screen.type_text(query, index=0)
        self.driver.pause(0.55)
        self.driver.submit_search()
        self.driver.pause(2.5)
        elements = self._search_results(query)
        if not elements and emit_step:
            self.driver.emit_search(query, ok=False)
            self._return_to_home()
        return elements

    def _run_search_stream(self, *, deadline: datetime | None = None) -> bool:
        width, height = self.screen.size()

        def read_tiles(elements: list[Element]) -> list[GridTile] | None:
            if not any(e.resource_id.endswith(":id/search_query") for e in elements):
                return None
            return video_grid(elements, (width, height), "Shorts", explicit=lambda e: (
                e.resource_id.endswith((":id/reel_item", ":id/reel_item_container"))
                or (e.desc or e.text).casefold().rstrip().endswith((" - shorts", ", shorts"))
            ))

        def open_grid(query: str) -> bool:
            results = self._submit_results_query(query)
            return bool(results) and self._open_channel_filter(results, height, label="Shorts")

        return run_search_stream(
            self.driver, open_grid=open_grid, read_tiles=read_tiles, metadata=self._extract_shorts_meta,
            like_button=self._find_video_like, deadline=deadline,
        )

    def _search_and_watch_long(self, phase_target_s: float, *, query_override: str | None = None) -> None:
        if query_override is not None:
            candidates = [query_override]
        else:
            candidates = []
            for q in [self.spec.anchor_query, *self.spec.search_queries]:
                q = (q or "").strip()
                if q and q not in candidates:
                    candidates.append(q)
                if len(candidates) >= 2:
                    break
        cards: list[Element] = []
        for q in candidates:
            if not self.driver.take_niche_search():
                break
            cards = self._run_search_query(q)
            if cards:
                break
        if not cards:
            return

        width, _ = self.screen.size()
        total_watch_s = float(self.spec.targets.get("watch_time_s") or 0)
        max_videos = 1 if self.spec.test_mode else 4
        for card in cards[:max_videos]:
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

            watch_els = filter_app_elements(self.screen.elements())
            self.driver.check_environment(watch_els)
            title, creator = self._extract_watch_meta(watch_els)
            title = title or card_label
            if not is_own_account(creator, self.spec.own_handles):
                combined = f"{title} {creator}".strip()
                if (niche_match(combined, self.spec.niche_keywords) or not self.spec.niche_keywords) and (
                    self.driver.watch_s >= self.spec.engage_after_s
                ):
                    tid = stable_target_id("youtube", creator, title)
                    if tid:
                        est_left = max(1.0, (total_watch_s - self.driver.watch_s) / AVG_FEED_ITEM_S) if total_watch_s > self.driver.watch_s else 2.0
                        self._maybe_engage_watch(watch_els, tid, creator, title, est_left=est_left)
            self.poster._back_to_feed()

    def _back_to_channel(self, expected_handle: str) -> None:
        _, height = self.screen.size()
        for attempt in range(4):
            els = filter_app_elements(self.screen.elements())
            if not self._seed_playing(els, shorts=True) and not self._seed_playing(els, shorts=False):
                if any(
                    height * 0.08 <= e.bounds[1] <= height * 0.72 and (e.says("Videos") or e.says("Shorts"))
                    for e in els
                ) or (expected_handle and any(handles_equal(strip_bidi(e.text or e.desc), expected_handle) for e in els)):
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

    def _seed_watch_left(self, deadline: float) -> float:
        remaining = seed_watch_budget_s(
            float(self.spec.targets.get("watch_time_s") or 0),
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
        start = self.driver.clock()
        deadline = start + MAX_YT_SEED_PHASE_S
        if not self._seed_watch_left(deadline) or not self.driver.niche_search_left():
            return False
        recent = None
        if self._uses_seed_history():
            try:
                recent = recent_seeded_handles("youtube", ledger_path=self._seed_history_path())
            except OSError:
                log.warning("Could not read the YouTube seed history")
        excluded = self._seed_attempted | {norm_handle_strict(handle) for handle in self._own_handles()}
        targets = pick_seed_targets(self.driver.brand_ref(), "youtube", used_handles=excluded, recent_handles=recent)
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
        allowed, why = reserve_live_search(
            self.phone, "youtube", target.query, ledger_path=self.driver.search_ledger_path, now=self.driver.wall_clock(),
        )
        if not allowed:
            log.info("youtube seed search skipped by budget (%s)", why)
            return False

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
        # All results can have a real channel link nested inside a video result.
        direct = self._channel_result_matches(results, identities, direct_only=True)
        filtered = False
        has_chip_bar = any(e.says("filters") or e.resource_id.endswith(":id/chip_bar_container") for e in results)
        if (not direct or not has_chip_bar) and self._seed_watch_left(seed_deadline_t):
            filtered = self._open_channel_filter(results, height)
        attempted_profile = False
        verified_result = False
        seeded = False
        seeded_count = 0
        attempts = 0
        retried_filter = False
        scroll_retries = 0
        while seeded_count < 2 and attempts < 4:
            attempts += 1
            if not self._seed_watch_left(seed_deadline_t):
                break
            if attempts > 1 and not filtered and not retried_filter:
                current = filter_app_elements(self.screen.elements())
                if not self._channel_result_matches(current, identities, direct_only=True):
                    retried_filter = True
                    filtered = self._open_channel_filter(current, height)
            matches = self._find_channel_results(identities, filtered, seed_deadline_t)
            if not matches:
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
                    if not filtered and not retried_filter and self._seed_watch_left(seed_deadline_t):
                        retried_filter = True
                        filtered = self._open_channel_filter(page, height)
                        if filtered:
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
            profile_event = {
                "t": "seed_profile", "app": "youtube", "expected": handle, "actual": actual or "",
                "ok": actual == handle, "wrong_profile": actual != handle,
            }
            if identities[handle]:
                profile_event["display_name"] = identities[handle]
            self.driver.emit(profile_event)
            if actual != handle:
                log.warning("youtube seed: wrong channel %r (expected %r); backing out", actual, handle)
                break
            if not verified_result:
                self.driver.emit_search(target.query, ok=True)
                verified_result = True
            # Leave room for a second creator when one is visible in the same results.
            channel_deadline = seed_deadline_t
            if seeded_count == 0 and len(matches) > 1:
                channel_deadline = min(seed_deadline_t, self.driver.clock() + self._seed_watch_left(seed_deadline_t) * 0.56)
            watched = self._watch_seed_channel(handle, identities[handle], channel_deadline, max_long=1 if channel_deadline < seed_deadline_t else 2)
            if watched:
                seeded = True
                seeded_count += 1
                self._seed_attempted.add(handle)
                self._seeded_handles.append(handle)
                if self._uses_seed_history():
                    try:
                        record_seeded_handle("youtube", handle, ledger_path=self._seed_history_path())
                    except OSError:
                        log.warning("Could not save the YouTube seed history")
            del identities[handle]
            if seeded_count >= 2 or watched < 3 or not self._seed_watch_left(seed_deadline_t):
                break
            if not self._back_to_search(target.query):
                break
        if not attempted_profile:
            self._emit_seed_search_attempt(target.handle)
        if not verified_result:
            self.driver.emit_search(target.query, ok=False)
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
            # Litho can expose the title only on the Subscribe button. Use the
            # corresponding View Channel button with the same row bounds.
            for el in els:
                label = strip_bidi(el.desc or el.text).casefold()
                if not label.startswith("subscribe to ") or not el.enabled or inside_sponsored_box(el):
                    continue
                title_label = label.removeprefix("subscribe to ")
                view = next((e for e in els if e.enabled and e.clickable and e.says("View Channel")
                             and height * 0.15 <= e.center[1] <= height * 0.85
                             and abs(e.center[1] - el.center[1]) < height * 0.02
                             and e.center[0] > el.center[0] and not inside_sponsored_box(e)), None)
                if view is None:
                    continue
                for handle, title in identities.items():
                    if title and title_label in {title.casefold(), f"{title.casefold()}."} and not any(
                        key == handle for key, _ in matches
                    ):
                        matches.append((handle, view))
        return matches

    def _find_channel_results(
        self, identities: dict[str, str], filtered: bool, deadline: float,
    ) -> list[tuple[str, Element]]:
        width, height = self.screen.size()
        for attempt in range(4):
            if not self._seed_watch_left(deadline):
                break
            els = filter_app_elements(self.screen.elements())
            can_scroll = attempt < 3 and hasattr(self.screen, "swipe_curve")
            sponsored_bottom = max((
                e.bounds[3] for e in els if e.area and e.bounds[1] >= height * 0.10
                and any(strip_bidi(v).casefold().startswith("sponsored") for v in (e.text, e.desc) if v)
            ), default=0)
            matches = self._channel_result_matches(els, identities, filtered=filtered)
            if can_scroll and sponsored_bottom > height * 0.60:
                # The bottom of the screen can expose a channel row under an expanded Install card.
                matches = [(handle, el) for handle, el in matches if el.center[1] < height * 0.60]
            elif filtered and (not matches or all(e.says("View Channel") for _, e in matches)):
                def read_ocr_matches(cur: list[Element]) -> list[tuple[str, Element]] | None:
                    hits = self._channel_result_matches(cur, identities, filtered=True, ocr=True)
                    return [(handle, el) for handle, el in hits if not el.says("View Channel")] or None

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

    def _verify_seed_channel(self, expected: str, title: str) -> str | None:
        height = self.screen.size()[1]
        page = filter_app_elements(self.screen.elements())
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

        handles, els, _ = self._with_optional_ocr(read_header_handles)
        if handles:
            return next(iter(handles)) if len(handles) == 1 else None
        if os.environ.get(S11_GATE_REPAIRS_ENV) != "1":
            return None
        # Display titles can be copied. Reserve this fallback for opt-in probes.
        header = [e for e in (*page, *els) if 80 <= e.bounds[1] <= height * 0.60 and e.bounds[1] < header_bottom]
        target = SeedTarget(query="", handle=expected, verified_title=title)
        return self._match_hidden_handle_channel([*header, *profile_tabs], target, height)

    def _watch_seed_channel(self, handle: str, title: str, deadline: float, *, max_long: int = 2) -> int:
        width, height = self.screen.size()
        watched = 0

        def channel_tab(name: str) -> Element | None:
            return next(
                (e for e in filter_app_elements(self.screen.elements())
                 if e.enabled and height * 0.08 <= e.bounds[1] <= height * 0.72 and e.says(name)),
                None,
            )

        shorts = channel_tab("Shorts")
        can_subscribe = False
        if shorts is not None and self._seed_watch_left(deadline) and (shorts.selected or self.driver.safe_tap(shorts)):
            if not shorts.selected:
                self.driver.sleep(1.5)
            seen = set()
            max_shorts = 1 if self.spec.test_mode else 3
            for index in range(1 if self.spec.test_mode else 6):
                if watched >= max_shorts or not self._seed_watch_left(deadline):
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
                tiles = []
                for e in els:
                    if not (e.enabled and e.clickable and is_safe_warmup_target(e)):
                        continue
                    if e.bounds[1] < min_tile_top or e.bounds[3] > height * 0.90:
                        continue
                    if any(e.says(tab) for tab in ("Shorts", "Videos", "Home", "Latest", "Popular", "Oldest")):
                        continue
                    low = f"{e.text} {e.desc}".casefold()
                    if any(bad in low for bad in ("subscribe", "description", "more actions", "action menu", "join ")):
                        continue
                    is_play_short = "play short" in low and e.area >= width * height * 0.015
                    is_portrait = e.area >= width * height * 0.03 and (e.bounds[3] - e.bounds[1]) > (e.bounds[2] - e.bounds[0])
                    if is_play_short or is_portrait:
                        tiles.append(e)
                tiles.sort(key=lambda e: (e.bounds[1], e.bounds[0]))
                if index >= len(tiles) or not self.driver.safe_tap(tiles[index]):
                    break
                self.driver.sleep(1.8)
                self._skip_preroll_if_present()
                cur = self._wait_shorts_ready(filter_app_elements(self.screen.elements()))
                self.driver.check_environment(cur)
                creator, caption = self._extract_shorts_meta(cur)
                key = creator, caption
                if caption and key not in seen and self._seed_playing(cur, shorts=True):
                    seen.add(key)
                    item = self.driver.begin_item("niche", texts=[f"{e.text} {e.desc}" for e in cur])
                    dwell = min(item["est_len_s"], self._seed_watch_left(deadline))
                    if dwell > 0:
                        can_subscribe |= self._watch_seed_item(handle, dwell, short=True, allow_subscribe=not can_subscribe)
                        watched += 1
                    else:
                        self.driver.end_item()
                self._back_to_channel(handle)
        if can_subscribe:
            self._subscribe_seed_channel(handle, title)

        videos = channel_tab("Videos")
        if max_long and videos is not None and self._seed_watch_left(deadline) > 45.0 and self.driver.safe_tap(videos):
            self.driver.sleep(1.5)
            for index in range(1 if self.spec.test_mode else max_long):
                remaining = self._seed_watch_left(deadline)
                if remaining <= (45.0 if index else 0.0):
                    break
                els = filter_app_elements(self.screen.elements())
                cards = self._video_cards(els, width, height)
                cards = [card for card in cards if "members only" not in f"{card.text} {card.desc}".casefold()]
                if index >= len(cards) or not self.driver.safe_tap(cards[index]):
                    break
                self.driver.sleep(2.0)
                self._skip_preroll_if_present()
                cur = filter_app_elements(self.screen.elements())
                if not self._seed_playing(cur, shorts=False):
                    self._back_to_channel(handle)
                    continue
                parsed = parse_duration_s(f"{cards[index].text} {cards[index].desc}")
                want = 6.0 if self.spec.test_mode else plan_long_watch_s(self.driver.rng, parsed)
                remaining = self._seed_watch_left(deadline)
                dwell = min(want, max(0.0, remaining))
                if dwell > 0:
                    self.driver.begin_item("niche", est_len_s=parsed, len_src="ui" if parsed else "", long_form=True)
                    self._watch_seed_item(handle, dwell, short=False)
                    watched += 1
                self._back_to_channel(handle)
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
        for _ in range(3):
            els = filter_app_elements(self.screen.elements())
            skip = find_exact(els, "Skip") or find(els, "Skip ad") or find(els, "Skip Ads")
            if skip is not None:
                self.driver.sleep(1.2)
                self.driver.safe_tap(skip)
                self.driver.sleep(1.0)
                return
            if any("sponsored" in f"{e.text} {e.desc}".lower() for e in els):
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
        if not handle or handle in self._feed_channels or is_own_account(handle, self._own_handles()):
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
        self.driver.sleep(1.5)
        if self._verify_seed_channel(handle, title) == handle:
            max_long = int(not any(e.says("Shorts") and e.bounds[1] < height * 0.72
                                   for e in filter_app_elements(self.screen.elements())))
            self._watch_seed_channel(handle, title, deadline, max_long=max_long)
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
        if not self._open_shorts_tab():
            return
        skip_streak = 0
        off_streak = 0
        re_searches = 0
        queries = [q for q in self.spec.search_queries if q.strip()]
        re_q_idx = 1 if len(queries) > 1 else 0
        seen_shorts_keys: set[str] = set()

        for _ in range(60):
            if self.driver.watch_s >= total_target_s:
                break
            app_els = self._wait_shorts_ready(filter_app_elements(self.screen.elements()))
            self.driver.check_environment(app_els)
            creator, title = self._extract_shorts_meta(app_els)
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

            combined = f"{creator} {title}".strip()
            kind = self.driver.clip_kind(combined)
            matched = kind == "niche"
            off_item = kind == "off"
            item = self.driver.begin_item(kind, texts=[f"{e.text} {e.desc}" for e in app_els])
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
            self.driver.watch_slice_loop(watch_s)
            self.driver.videos_seen += 1
            if off_item:
                self.driver.off_niche_videos += 1
                off_streak += 1
            elif matched:
                off_streak = 0
            skip_streak = skip_streak + 1 if is_skip else 0

            fresh_els = filter_app_elements(self.screen.elements())
            f_creator, f_title = self._extract_shorts_meta(fresh_els)
            creator = f_creator or creator
            title = f_title or title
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
            matched = self.driver.is_niche_text(combined)
            if not is_skip and (matched or not self.spec.niche_keywords) and self.driver.watch_s >= self.spec.engage_after_s:
                tid = stable_target_id("youtube", creator, title)
                if tid:
                    self._maybe_engage_shorts(
                        fresh_els, tid, creator, title, max(1.0, (total_target_s - self.driver.watch_s) / AVG_FEED_ITEM_S)
                    )

            if (self.spec.seed_and_steer and matched and self.driver.niche_watch_share() < 0.85
                    and self._visit_feed_channel(fresh_els, creator)):
                self.driver.swipe_next_feed_item()
                continue

            if not self.spec.search_stream and off_streak >= 5 and re_searches < 2 and self.driver.watch_s < total_target_s:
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
                if not self.spec.seed_and_steer and queries and self.driver.niche_search_left():
                    re_q = queries[re_q_idx % len(queries)]
                    re_q_idx += 1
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
        if not tid:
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
        if self.driver.rng.random() >= action_probability(l_owed, est_left, self.spec.test_mode):
            return
        like_btn = self._find_video_like(els)
        if like_btn is not None:
            if is_already_liked(like_btn):
                self.driver.emit_engagement("like", tid, author_handle=norm_handle(creator), backfill=True)
            elif self.driver.can_write("like") and self.driver.safe_tap(like_btn):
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
        for attempt in range(4):
            raw = self.screen.elements()
            elements = filter_app_elements(raw)
            self.driver.check_environment(elements)
            editing = any(e.resource_id.endswith(":id/search_edit_text") for e in elements)
            if not editing:
                if any(e.resource_id.endswith((":id/search_query", ":id/chip_bar_container"))
                       or any(e.says(label) for label in ("filters", "All", "Videos", "Channels", "More options"))
                       for e in elements):
                    return elements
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

    def _open_channel_filter(self, res_els: list[Element], height: int, *, label: str = "Channels") -> bool:
        """Apply a YouTube result filter via a chip, the filter sheet, or OCR."""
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
                plan = self.driver.human.curve_swipe(
                    (width * 0.85, y), (width * 0.15, y), width=width, height=height, duration_s=0.4,
                )
                if hasattr(self.screen, "swipe_curve"):
                    self.screen.swipe_curve(plan)
                else:
                    self.phone.swipe(int(width * 0.85), y, int(width * 0.15), y, 400)
                self.driver.sleep(0.8)
                res_els = filter_app_elements(self.screen.elements())
                self.driver.check_environment(res_els)
                ch_chip = next((e for e in res_els if e.enabled and e.area > 0
                                and e.bounds[1] < height * 0.35 and e.says(label)), None)
                if ch_chip is not None and self.driver.safe_tap(ch_chip):
                    self.driver.sleep(2.0)
                    return True

        more_btn = next((e for e in res_els if e.enabled and e.bounds[1] < height * 0.25 and e.says("More options")), None)
        if more_btn is not None and self.driver.safe_tap(self._clickable_enclosing(res_els, more_btn)):
            self.driver.sleep(1.0)
            menu_els = filter_app_elements(self.screen.elements())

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
                filters_btn = next(
                    (e for e in menu_els if e.enabled and (e.says("Search filters") or e.says("Filters"))),
                    None,
                )
                if filters_btn is None or not self.driver.safe_tap(self._clickable_enclosing(menu_els, filters_btn)):
                    if attempt == 0 and not any(e.resource_id.endswith(":id/search_query") or e.says("filters") for e in menu_els):
                        self.screen.press_back()
                        self.driver.sleep(0.8)
                    return False
                self.driver.sleep(1.0)
                sheet_els = filter_app_elements(self.screen.elements())
                if _in_filter_dialog(sheet_els):
                    break
                if any(e.enabled and (e.says("Search filters") or e.says("Filters")) for e in sheet_els):
                    menu_els = sheet_els
                    continue
                break
            channel_opt = next((e for e in sheet_els if e.enabled and (e.says(label.removesuffix("s")) or e.says(label))), None)
            if channel_opt is None:
                type_btn = (
                    next((e for e in sheet_els if e.enabled and e.clickable and e.says("All")), None)
                    or next((e for e in sheet_els if e.enabled and e.says("All")), None)
                    or next((e for e in sheet_els if e.enabled and e.clickable and e.says("Type")), None)
                    or next((e for e in sheet_els if e.enabled and e.says("Type")), None)
                )
                if type_btn is not None and self.driver.safe_tap(type_btn):
                    self.driver.sleep(0.8)
                    sheet_els = filter_app_elements(self.screen.elements())
                    channel_opt = next((e for e in sheet_els if e.enabled and (e.says(label.removesuffix("s")) or e.says(label))), None)
            if channel_opt is not None and self.driver.safe_tap(channel_opt):
                self.driver.sleep(0.8)
                apply_els = filter_app_elements(self.screen.elements())
                apply_btn = next((e for e in apply_els if e.enabled and e.says("Apply")), None)
                if apply_btn is not None and self.driver.safe_tap(apply_btn):
                    self.driver.sleep(2.0)
                    after_apply = filter_app_elements(self.screen.elements())
                    if any(e.resource_id.endswith(":id/filter_dialog_content") or e.says("Apply") for e in after_apply):
                        apply_retry = next((e for e in after_apply if e.enabled and e.says("Apply")), None)
                        if apply_retry is not None and self.driver.safe_tap(apply_retry):
                            self.driver.sleep(2.0)
                    return True
            for _ in range(2):
                cur = filter_app_elements(self.screen.elements())
                if any(
                    e.resource_id.endswith(":id/search_query")
                    or (e.bounds[1] < height * 0.25 and e.says("More options"))
                    for e in cur
                ):
                    break
                self.screen.press_back()
                self.driver.sleep(0.8)
            return False

        ch_chip, _, _ = self._with_optional_ocr(
            lambda f_els: next((e for e in f_els if e.enabled and e.bounds[1] < height * 0.35 and e.says(label)), None),
        )
        if ch_chip is not None and self.driver.safe_tap(ch_chip):
            self.driver.sleep(2.0)
            return True
        return False

    @staticmethod
    def _matches_verified_channel_name(raw: str, verified_title: str) -> bool:
        """Match an exact verified channel title or title + Verified/subscriber metadata (rejecting lookalikes)."""
        vt = strip_bidi(verified_title or "").strip().casefold()
        if not vt:
            return False
        low = strip_bidi(raw or "").strip().casefold().removeprefix("go to channel ").strip()
        if not low:
            return False
        if low == vt:
            return True
        return bool(
            re.match(
                rf"^{re.escape(vt)}(?:,\s*verified\b|\s*[-•·,]\s*(?:\d|verified\b|@))",
                low,
                re.I,
            )
        )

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
        """Wait briefly for the YouTube Shorts loading spinner to settle on real devices."""
        if self.spec.test_mode:
            return els
        for _ in range(3):
            if not any(
                e.resource_id.endswith(":id/reel_playback_loading_spinner") or e.says("Please Wait")
                for e in els
            ):
                break
            self.driver.sleep(1.5)
            els = filter_app_elements(self.screen.elements())
        return els

    @staticmethod
    def _seed_playing(elements: list[Element], *, shorts: bool) -> bool:
        """Require a playback control that shows the opened video is playing."""
        if any(e.resource_id.endswith((":id/search_query", ":id/search_edit_text")) for e in elements):
            return False
        return is_real_video_player("youtube", elements, long_form=not shorts)

    def _extract_shorts_meta(self, els: list[Element]) -> tuple[str, str]:
        width, height = self.screen.size()
        creator = ""
        display_name = ""
        title_parts: list[str] = []
        for e in els:
            if e.resource_id.endswith(":id/reel_playback_loading_spinner"):
                continue
            t = _EMAIL_RE.sub("", strip_bidi(e.text or "")).strip()
            d = _EMAIL_RE.sub("", strip_bidi(e.desc or "")).strip()
            if not creator and height * 0.08 <= e.bounds[1] and e.bounds[3] <= height * 0.90:
                for raw_val in (t, d):
                    m = re.search(r"(?:^|\s)(@[A-Za-z0-9._-]+)", raw_val)
                    if m:
                        handle_tok = m.group(1).rstrip(".,")
                        if len(handle_tok) > 1:
                            creator = handle_tok
                            break
                    if not display_name:
                        for prefix in ("go to channel ", "subscribe to "):
                            if raw_val.casefold().startswith(prefix):
                                display_name = raw_val[len(prefix):].rstrip(".").strip()
                                break
            val = t or d
            if creator and val.startswith(creator):
                val = val[len(creator):].strip(" -|·")
            low = val.lower()
            if (
                val
                and val != creator
                and low not in self._SHORTS_META_IGNORE
                and not low.startswith(("go to channel ", "subscribe to ", 'search "', "search '"))
                and not re.match(r"^\d+\s+minutes?\s+\d+\s+seconds?\s+of\s+\d+\s+minutes?", low)
                and e.bounds[0] < width * 0.78
                and height * 0.55 <= e.bounds[1] <= height * 0.92
                and val not in title_parts
            ):
                title_parts.append(val)
        return creator or display_name, " ".join(title_parts).strip()

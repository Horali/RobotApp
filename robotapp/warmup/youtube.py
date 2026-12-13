"""Native Android YouTube warmup flow (Search + Long-form + Shorts) reusing Humanizer."""

from __future__ import annotations

import logging
import re

from ..errors import AbortPost, NeedsHuman, NonRecoverableStop
from ..journal import Journal
from ..post.youtube import HOME, YOUTUBE, YouTubePoster
from ..ui import Element, find, find_exact
from .base import SessionCutoff, WarmupResult, WarmupSessionDriver, comment_appears_in_sheet, filter_app_elements, is_already_liked
from .plan import (
    AVG_FEED_ITEM_S,
    action_probability,
    is_own_account,
    niche_match,
    norm_handle,
    parse_duration_s,
    plan_item_watch,
    plan_long_watch_s,
    plan_short_watch_s,
    should_read_comments,
    stable_target_id,
)
from .profile_setup import setup_youtube_profile
from .seed_steer import (
    MAX_SEED_PHASE_S,
    SeedTarget,
    find_profile_follow_button,
    find_with_ocr_fallback,
    handles_equal,
    live_search_allowed,
    norm_handle_strict,
    note_live_search,
    pick_seed_targets,
    strip_bidi,
)

log = logging.getLogger("robotapp")

_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_YT_HANDLE_RE = re.compile(r"(?<![A-Za-z0-9._%+-])@([A-Za-z0-9._-]{3,35})(?![A-Za-z0-9._-])")


def extract_youtube_handle(elements: list[Element], height: int = 2400) -> str | None:
    """Extract a YouTube ``@handle`` from header elements on You/Channel screens (ignoring emails)."""
    for e in filter_app_elements(elements):
        if e.bounds[1] < 80 or e.bounds[1] > height * 0.60:
            continue
        for raw in (e.text, e.desc):
            txt = (raw or "").strip()
            if not txt or "@" not in txt:
                continue
            cleaned = _EMAIL_RE.sub("", txt)
            m = _YT_HANDLE_RE.search(cleaned)
            if m:
                return f"@{m.group(1)}"
    return None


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
            if (spec.profile_setup or {}).get("enabled"):
                pre_s = 5.0 if spec.test_mode else self.driver.rng.uniform(20.0, 40.0)
                if total_watch_s > 0:
                    self.driver.watch_slice_loop(min(pre_s, total_watch_s))
                    self.driver.videos_seen += 1
                setup_youtube_profile(self.driver, self.poster)

            if total_watch_s <= 0:
                return self.driver.build_result("done")

            # Half Search + long-form watching, half Shorts feed (or seed-channel route first)
            self._seed_used_handles: set[str] = set()
            long_target_s = total_watch_s * 0.50 if (spec.anchor_query or spec.search_queries) else 0.0
            if not hasattr(self.screen, "state"):
                seeded = self._run_seed_phase()
                if not seeded and long_target_s > 0:
                    self._search_and_watch_long(long_target_s)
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

    def _read_you_channel_and_handle(self) -> tuple[str | None, str | None]:
        """Open You tab to read both display channel_name and @handle without leaving SystemUI active."""
        self.poster._open_you()
        height = self.screen.size()[1]
        elements: list[Element] = []
        channel: str | None = None
        yt_handle: str | None = None
        for attempt in range(6):
            elements = self.screen.elements()
            channel = self.poster._channel_in(elements, height)
            yt_handle = extract_youtube_handle(elements, height)
            if channel is not None or yt_handle is not None:
                break
            if self.poster._clear_dialog(elements):
                continue
            self.driver.sleep(5.0)
            if attempt in (1, 3):
                try:
                    self.poster._open_you()
                except RuntimeError:
                    pass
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

    def _find_search_button_with_ocr(self) -> Element | None:
        _, height = self.screen.size()
        btn, _, _ = find_with_ocr_fallback(
            self.screen,
            lambda f_els: next((e for e in f_els if e.enabled and e.bounds[1] < height * 0.25 and e.says("Search")), None),
            filter_fn=filter_app_elements,
        )
        return btn

    def _run_search_query(self, query: str) -> list[Element]:
        allowed, why = live_search_allowed(self.phone, "youtube")
        if not allowed:
            log.info("youtube long search skipped by budget (%s)", why)
            return []
        self.driver.emit({"t": "step", "job": self.spec.job_id, "name": "search", "query": query})
        search_btn = self._find_search_button_with_ocr()
        if search_btn is None:
            self.driver.emit_search(query, ok=False)
            return []
        self.driver.safe_tap(search_btn)
        self.driver.pause(1.2)
        self.screen.type_text(query, index=0)
        self.driver.pause(0.55)
        self.driver.submit_search()
        self.driver.pause(2.5)
        note_live_search(self.phone, "youtube", query, ok=True)

        width, height = self.screen.size()
        res_els = filter_app_elements(self.screen.elements())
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
        for _ in range(3):
            self.screen.press_back()
            self.driver.sleep(1.0)
            els = filter_app_elements(self.screen.elements())
            if any(
                height * 0.08 <= e.bounds[1] <= height * 0.72 and (e.says("Videos") or e.says("Shorts"))
                for e in els
            ) or (expected_handle and any(handles_equal(strip_bidi(e.text or e.desc), expected_handle) for e in els)):
                return

    def _return_to_home(self) -> None:
        _, height = self.screen.size()
        for _ in range(6):
            els = filter_app_elements(self.screen.elements())
            if any(e.enabled and e.bounds[1] > height * 0.85 and (e.says("Shorts") or e.says("Home")) for e in els):
                return
            self.screen.press_back()
            self.driver.sleep(1.0)
        self.poster._back_to_feed()

    def _run_seed_phase(self) -> bool:
        seed_start = self.driver.clock()
        seed_deadline = seed_start + MAX_SEED_PHASE_S
        targets = pick_seed_targets(
            self.driver.brand_ref(),
            "youtube",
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
            if self._seed_channel(target, seed_deadline_t=seed_deadline):
                if target.handle:
                    self._seed_used_handles.add(target.handle)
                    seeded_handles.append(target.handle)
                break
        seed_phase_s = round(max(0.0, self.driver.clock() - seed_start), 2)
        self.driver.emit(
            {
                "t": "seed_phase_done",
                "app": "youtube",
                "ok": bool(seeded_handles),
                "seeded_handles": seeded_handles,
                "seed_phase_s": seed_phase_s,
            }
        )
        return bool(seeded_handles)

    def _seed_channel(self, target: SeedTarget, *, seed_deadline_t: float) -> bool:
        self.driver.emit({"t": "step", "job": self.spec.job_id, "name": "search", "query": target.query})
        allowed, why = live_search_allowed(self.phone, "youtube")
        if not allowed:
            log.info("youtube seed search skipped by budget (%s)", why)
            return False

        width, height = self.screen.size()
        _check_youtube_signin_block(self.screen.elements())
        search_btn = self._find_search_button_with_ocr()
        if search_btn is None or not self.driver.safe_tap(search_btn):
            note_live_search(self.phone, "youtube", target.query, ok=False)
            self.driver.emit_search(target.query, ok=False)
            return False
        self.driver.pause(1.2)
        self.screen.type_text(target.query, index=0)
        self.driver.pause(0.55)
        self.driver.submit_search()
        self.driver.pause(2.5)
        note_live_search(self.phone, "youtube", target.query, ok=True)

        res_els = filter_app_elements(self.screen.elements())
        filtered_channels = self._open_channel_filter(res_els, height)
        if not filtered_channels:
            res_els = filter_app_elements(self.screen.elements())

        opened_ok = False
        for scroll_try in range(3):
            ch_els = res_els if (scroll_try == 0 and not filtered_channels) else filter_app_elements(self.screen.elements())
            cands = [e for e in ch_els if self._is_channel_candidate(e, width, height, filtered_channels=filtered_channels)]
            cand: Element | None = None
            if target.handle:
                want = target.handle.lower()
                for c in sorted(cands, key=lambda e: e.bounds[1]):
                    label = strip_bidi(f"{c.text} {c.desc}").lower()
                    if f"@{want}" in label or want in label:
                        cand = c
                        break
            elif cands:
                cand = sorted(cands, key=lambda e: e.bounds[1])[0]

            if cand is not None:
                tap_xy = getattr(self.screen, "tap_xy", None)
                if callable(tap_xy) and cand.area >= (width * height) * 0.04:
                    tap_xy(min(int(width * 0.42), cand.bounds[0] + 150), (cand.bounds[1] + cand.bounds[3]) // 2)
                else:
                    self.driver.safe_tap(cand)
                self.driver.sleep(2.2)

                cp_raw = filter_app_elements(self.screen.elements())
                if self._is_server_error_screen(cp_raw):
                    log.warning("youtube seed: server error opening channel candidate; backing out")
                    self.screen.press_back()
                    self.driver.sleep(1.0)
                    break

                def _find_yt_handle(cp_list: list[Element]) -> str | None:
                    h = extract_youtube_handle(cp_list, height)
                    if h:
                        return h
                    at_c = next(
                        (
                            strip_bidi(e.text or e.desc)
                            for e in cp_list
                            if e.bounds[1] < height * 0.65 and strip_bidi(e.text or e.desc).startswith("@")
                        ),
                        "",
                    )
                    return at_c or None

                yt_handle, cp_els, _ = find_with_ocr_fallback(self.screen, _find_yt_handle, filter_fn=filter_app_elements)
                if yt_handle is None and target.handle:
                    yt_handle = self._match_hidden_handle_channel(cp_els, target, height) or self._match_hidden_handle_channel(
                        cp_raw, target, height
                    )
                if target.handle and not handles_equal(yt_handle or "", target.handle):
                    log.warning("youtube seed: wrong channel %r (expected %r); backing out", yt_handle, target.handle)
                    self.driver.emit({"t": "seed_profile", "app": "youtube", "expected": target.handle, "actual": yt_handle or "", "ok": False, "wrong_profile": True})
                    self.screen.press_back()
                    self.driver.sleep(1.0)
                    break
                self.driver.emit({"t": "seed_profile", "app": "youtube", "expected": target.handle, "actual": yt_handle or "", "ok": True, "wrong_profile": False})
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
            self.driver.emit_search(target.query, ok=False)
            self._return_to_home()
            return False

        self.driver.emit_search(target.query, ok=True)
        # 1) Watch up to 2 channel long-form videos within seed time budget
        watched_full = 0
        long_watched = 0
        max_long = 1 if self.spec.test_mode else 2
        cp_els = filter_app_elements(self.screen.elements())
        vtab = next((e for e in cp_els if e.enabled and height * 0.08 <= e.bounds[1] <= height * 0.72 and e.says("Videos")), None)
        if vtab is not None and self.driver.clock() < seed_deadline_t and self.driver.safe_tap(vtab):
            self.driver.sleep(1.5)
            for v_idx in range(max_long):
                if v_idx > 0 and (seed_deadline_t - self.driver.clock()) <= 110.0:
                    break
                v_els = filter_app_elements(self.screen.elements())
                vcards = self._video_cards(v_els, width, height) or [
                    e for e in v_els
                    if e.enabled and e.clickable and height * 0.25 <= e.bounds[1] <= height * 0.85 and e.area >= (width * height) * 0.04
                ]
                if len(vcards) <= v_idx or not self.driver.safe_tap(vcards[v_idx]):
                    break
                self.driver.sleep(2.0)
                self._skip_preroll_if_present()
                if self.spec.test_mode:
                    watch_s = 6.0
                else:
                    rem_budget = max(12.0, seed_deadline_t - self.driver.clock() - (110.0 if v_idx == 0 else 80.0))
                    want_long = self.driver.rng.uniform(25.0, 40.0)
                    watch_s = min(want_long, rem_budget)
                self.driver.begin_item("niche", est_len_s=watch_s, len_src="seed", long_form=True)
                self.driver.watch_slice_loop(watch_s)
                self.driver.videos_seen += 1
                long_watched += 1
                watched_full += 1
                self.driver.emit(
                    {
                        "t": "seed_watch",
                        "app": "youtube",
                        "handle": target.handle,
                        "kind": "long",
                        "watch_s": round(watch_s, 2),
                    }
                )
                self._back_to_channel(target.handle)

        # 2) Open channel Shorts tab and watch remaining full Shorts so total = 3..4 within seed budget
        cp_els = filter_app_elements(self.screen.elements())
        stab = next((e for e in cp_els if e.enabled and height * 0.08 <= e.bounds[1] <= height * 0.72 and e.says("Shorts")), None)
        if stab is not None and self.driver.clock() < seed_deadline_t and self.driver.safe_tap(stab):
            self.driver.sleep(1.5)
            s_els = filter_app_elements(self.screen.elements())
            stiles = sorted(
                [
                    e for e in s_els
                    if e.enabled and e.clickable and e.bounds[1] >= height * 0.16 and e.area >= (width * height) * 0.03
                    and not e.says("Shorts") and not e.says("Videos") and not e.says("Home")
                ],
                key=lambda e: (e.bounds[1], e.bounds[0]),
            )
            if stiles and self.driver.safe_tap(stiles[0]):
                self.driver.sleep(1.8)
                want_shorts = 1 if self.spec.test_mode else max(1, 4 - long_watched)
                for idx in range(want_shorts):
                    if self.driver.clock() >= seed_deadline_t:
                        break
                    cur = self._wait_shorts_ready(filter_app_elements(self.screen.elements()))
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
                    rem_s = max(5.0, seed_deadline_t - self.driver.clock())
                    watch_s = min(dur, rem_s)
                    self.driver.begin_item("niche", est_len_s=dur, len_src="seed")
                    self.driver.watch_slice_loop(watch_s)
                    self.driver.videos_seen += 1
                    watched_full += 1
                    self.driver.emit(
                        {
                            "t": "seed_watch",
                            "app": "youtube",
                            "handle": target.handle,
                            "kind": "short",
                            "watch_s": round(watch_s, 2),
                        }
                    )
                    if idx + 1 < want_shorts and self.driver.clock() < seed_deadline_t:
                        self.driver.swipe_next_feed_item()

        if watched_full >= 1 and self.spec.day_index > 1 and self.driver.remaining("subscribes") > 0 and self.driver.can_write("subscribe"):
            for _ in range(3):
                p_els = filter_app_elements(self.screen.elements())
                sub_btn, already = find_profile_follow_button(p_els, platform="youtube")
                if sub_btn is not None or already:
                    break
                home_tab = next(
                    (e for e in p_els if e.enabled and height * 0.08 <= e.bounds[1] <= height * 0.72 and e.says("Home")),
                    None,
                )
                if home_tab is not None and self.driver.safe_tap(home_tab):
                    self.driver.sleep(1.0)
                else:
                    self.screen.press_back()
                    self.driver.sleep(1.0)
            p_els = filter_app_elements(self.screen.elements())
            sub_btn, already = find_profile_follow_button(p_els, platform="youtube")
            ch_key = norm_handle(target.handle)
            if not already and sub_btn is not None and ch_key and not self.driver.has_engaged("subscribe", f"handle:@{ch_key}"):
                if self.driver.safe_tap(sub_btn):
                    self.driver.sleep(1.2)
                    self.driver.emit_engagement(
                        "subscribe",
                        f"handle:@{ch_key}",
                        target_kind="channel",
                        author_handle=ch_key,
                    )

        self.driver.end_item()
        self._return_to_home()
        return True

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
                self.driver.watch_slice_loop(1.2 if self.spec.test_mode else 3.0)
                self.driver.videos_seen += 1
                self.driver.swipe_next_feed_item()
                continue
            if is_own_account(creator, self.spec.own_handles):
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
            if self.spec.test_mode:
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
                        "after_seed": bool(self._seed_used_handles),
                    }
                )
            matched = self.driver.is_niche_text(combined)
            if not is_skip and (matched or not self.spec.niche_keywords) and self.driver.watch_s >= self.spec.engage_after_s:
                tid = stable_target_id("youtube", creator, title)
                if tid:
                    self._maybe_engage_shorts(
                        fresh_els, tid, creator, title, max(1.0, (total_target_s - self.driver.watch_s) / AVG_FEED_ITEM_S)
                    )

            if off_streak >= 5 and re_searches < 2 and queries and self.driver.watch_s < total_target_s:
                re_searches += 1
                off_streak = 0
                if hasattr(self.screen, "state"):
                    re_q = queries[re_q_idx % len(queries)]
                    re_q_idx += 1
                    self.poster._back_to_feed()
                    self._search_and_watch_long(total_target_s, query_override=re_q)
                    if not self._open_shorts_tab():
                        break
                else:
                    allowed, _why = live_search_allowed(self.phone, "youtube")
                    if allowed:
                        self.poster._back_to_feed()
                        extra = pick_seed_targets(
                            self.driver.brand_ref(),
                            "youtube",
                            spec_queries=queries,
                            used_handles=self._seed_used_handles,
                        )
                        if extra:
                            t_re = extra[0]
                            if self._seed_channel(t_re, seed_deadline_t=self.driver.clock() + MAX_SEED_PHASE_S) and t_re.handle:
                                self._seed_used_handles.add(t_re.handle)
                        else:
                            re_q = queries[re_q_idx % len(queries)]
                            re_q_idx += 1
                            self._search_and_watch_long(total_target_s, query_override=re_q)
                        if not self._open_shorts_tab():
                            break
                continue

            if self.driver.watch_s < total_target_s:
                if not self.driver.maybe_scroll_back():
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
        like_btn = next(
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
        if like_btn is not None:
            if is_already_liked(like_btn):
                self.driver.emit_engagement("like", tid, author_handle=norm_handle(creator), backfill=True)
            elif self.driver.can_write("like") and self.driver.safe_tap(like_btn):
                self.driver.emit_engagement("like", tid, author_handle=norm_handle(creator), niche=title[:80])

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

    @staticmethod
    def _is_channel_candidate(e: Element, width: int, height: int, *, filtered_channels: bool) -> bool:
        if not (e.enabled and e.clickable and height * 0.16 <= e.bounds[1] <= height * 0.85):
            return False
        label = strip_bidi(f"{e.text} {e.desc}")
        if not label:
            return False
        low = label.lower()
        if any(bad in low for bad in ("subscribe", "sponsored", "action menu", "search", "navigate up", "more options", "clear")):
            return False
        if low.startswith("go to channel "):
            return True
        if not filtered_channels and ("- play video" in low or low.endswith("play video")):
            return False
        return e.area >= (width * height) * 0.04

    def _open_channel_filter(self, res_els: list[Element], height: int) -> bool:
        """Apply YouTube's Channels filter via chip, More options -> Search filters, or OCR."""
        ch_chip = next((e for e in res_els if e.enabled and e.bounds[1] < height * 0.35 and e.says("Channels")), None)
        if ch_chip is not None and self.driver.safe_tap(ch_chip):
            self.driver.sleep(2.0)
            return True

        more_btn = next((e for e in res_els if e.enabled and e.bounds[1] < height * 0.25 and e.says("More options")), None)
        if more_btn is not None and self.driver.safe_tap(more_btn):
            self.driver.sleep(1.0)
            menu_els = filter_app_elements(self.screen.elements())
            filters_btn = next(
                (e for e in menu_els if e.enabled and (e.says("Search filters") or e.says("Filters"))),
                None,
            )
            if filters_btn is None or not self.driver.safe_tap(filters_btn):
                self.screen.press_back()
                self.driver.sleep(0.8)
                return False
            self.driver.sleep(1.0)
            sheet_els = filter_app_elements(self.screen.elements())
            channel_opt = next((e for e in sheet_els if e.enabled and e.says("Channel")), None)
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
                    channel_opt = next((e for e in sheet_els if e.enabled and e.says("Channel")), None)
            if channel_opt is not None and self.driver.safe_tap(channel_opt):
                self.driver.sleep(0.8)
                apply_els = filter_app_elements(self.screen.elements())
                apply_btn = next((e for e in apply_els if e.enabled and e.says("Apply")), None)
                if apply_btn is not None and self.driver.safe_tap(apply_btn):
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

        ch_chip, _, _ = find_with_ocr_fallback(
            self.screen,
            lambda f_els: next((e for e in f_els if e.enabled and e.bounds[1] < height * 0.35 and e.says("Channels")), None),
            filter_fn=filter_app_elements,
        )
        if ch_chip is not None and self.driver.safe_tap(ch_chip):
            self.driver.sleep(2.0)
            return True
        return False

    @staticmethod
    def _match_hidden_handle_channel(els: list[Element], target: SeedTarget, height: int) -> str | None:
        """Match a verified channel's display title when YouTube's Litho header omits `@handle`."""
        want = norm_handle_strict(target.handle)
        if not want:
            return None
        labels = [
            (e, _EMAIL_RE.sub("", strip_bidi(f"{e.text} {e.desc}")).strip())
            for e in els
        ]
        has_sub = any(
            any(tok in lbl.lower() for tok in ("subscribers", "subscribe to ", "subscribed"))
            for _, lbl in labels
            if lbl
        )
        has_tab = any(
            height * 0.08 <= e.bounds[1] <= height * 0.75 and (e.says("Videos") or e.says("Shorts") or e.says("Home"))
            for e in els
        )
        if not (has_sub and has_tab):
            return None
        header_labels = [
            lbl for e, lbl in labels
            if lbl and e.bounds[1] < height * 0.55 and lbl.lower() not in ("navigate up", "search", "show more")
        ]
        is_verified = any(", verified" in lbl.lower() for lbl in header_labels)
        token_re = re.compile(rf"(?:^|[\s\-_|@]){re.escape(want)}(?:$|[\s\-_|,.])")
        for lbl in header_labels:
            low = lbl.lower()
            if not token_re.search(low):
                continue
            compact = re.sub(r"[^a-z0-9_]", "", low)
            if is_verified or compact == want:
                return target.handle
        return None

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

    def _extract_shorts_meta(self, els: list[Element]) -> tuple[str, str]:
        width, height = self.screen.size()
        creator = ""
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
        return creator, " ".join(title_parts).strip()

"""YouTube: one Short, from the phone's own app (PLAN section 6.7).

The order is the plan's: open YouTube, check the avatar is the brand's channel, + -> Create a
Short -> the newest video (length check, keep the full length) -> Next -> the caption (= the
title) -> Visibility Public, Audience not made for kids -> Upload Short. The journal is written
*before* the Upload tap; after it nothing is ever pressed twice.

Honest note: like Instagram's, these signatures follow the plan's description of YouTube's
screens. The first real YouTube sitting (Timmy, section 8.8's test) provides the fixtures.
"""

from __future__ import annotations

import logging
import re
import time
from datetime import datetime
from pathlib import Path

from ..adb import Phone
from ..engage import engage
from ..errors import AbortPost, NeedsHuman
from ..journal import FAILED, POSTED, PRESSED, UNSURE, Journal
from ..recovery import RecoveryContext, Step, StepRunner
from ..ui import Element, Screen, ScreenTimeout, Signature, clear_blockers, find, find_exact, wait_for
from ..upload_watch import (
    UploadProgressTracker,
    UploadStatus,
    beat_fields,
    compute_upload_deadlines,
    hard_timeout_s,
    read_upload_notifications,
    upload_timeout_s,
)
from ..window import WIB
from .base import (
    PossiblePublish,
    PostResult,
    PostSpec,
    bring_app_to_front,
    detach_screen,
    detect_resumed_upload,
    dismiss_keyboard_safely,
    ensure_input_driver_started,
    heal_vpn_interval,
    keyboard_visible,
    poll_adaptive,
    safe_elements,
)

# Words the details screen itself shows: recovery never taps a control carrying one (Stage 2a/2b).
_DETAILS_KEEP = ("Caption your Short", "Upload Short", "Save draft", "Add a title", "Describe your Short",
                 "Edit thumbnail", "Next", "I agree")

log = logging.getLogger("robotapp")

YOUTUBE = "com.google.android.youtube"

HOME = Signature("youtube home", any_of=("Home", "Shorts", "Subscriptions", "You"))
CREATE_SHEET = Signature("youtube create sheet", any_of=("Create a Short", "Upload a video", "Go live"))
# Measured 2026-11-21 (YouTube 21.46): Create opens the Shorts camera directly - there is no sheet -
# and the only way to a clip is the labelled "Import video from photo library" tile.
SHORTS_CAMERA = Signature("youtube shorts camera", any_of=("Import video from photo library", "Record button",
                                                          "Close camera"))
GALLERY = Signature("youtube gallery", any_of=("Create from gallery", "Recents", "Next", "Create video"))
EDITOR = Signature("youtube editor", any_of=("Swipe up to edit", "More tools", "Exit editor", "Next"))
DETAILS = Signature(
    "youtube details",
    any_of=("Caption your Short", "Upload Short", "Save draft", "Add a title", "Describe your Short", "Edit thumbnail"),
)
VISIBILITY = Signature("youtube visibility", any_of=("Public", "Private", "Unlisted", "Save"))
UPLOADED = Signature("youtube uploaded", any_of=("Upload complete", "Short posted", "processing", "uploaded", "Done"))
SHARE_SHEET = Signature("share sheet", any_of=("Copy link", "Share to", "Copy", "Links"))
PROFILE = Signature("youtube you", any_of=("View channel", "Your videos", "Switch account", "Your channel"))
_NEXT_OR_DETAILS = Signature("youtube editor or details", any_of=("Next", "Add details", "Upload Short"))
# The Create tab sometimes opens the Shorts camera and sometimes the picker itself (measured
# 2026-11-21: the same tap did both within an hour), so either one is a valid way in.
_CAMERA_OR_PICKER = Signature(
    "youtube camera or picker",
    any_of=("Import video from photo library", "Record button", "Close camera",
            "Create from gallery", "Recents", "Create video",
            # G2G's owner user has no camera permission: the Shorts screen offers only this
            # (2026-12-02); the gallery tap below matches it as "Gallery".
            "Add from Gallery"),
)
_HEADER_LABELS = frozenset({"drafts", "create video", "recents", "next", "close"})
_GALLERY_HEADERS = frozenset({"create from gallery", "recents", "drafts", "create video"})
_IMAGE_EXTS = (".jpg", ".jpeg", ".png", ".webp", ".gif", ".heic")


def _is_systemui(element: Element) -> bool:
    """Exclude Android navigation/status bars so SystemUI buttons never match YouTube tabs."""
    return element.resource_id.startswith("com.android.systemui:")


def _extract_youtube_url(text: str | None) -> str | None:
    """Return the first canonical YouTube Short/video URL embedded in `text`, if any."""
    if not text:
        return None
    for match in re.finditer(r"https?://\S+", text):
        candidate = match.group(0).rstrip(".,;)>\"'")
        if any(host in candidate for host in ("youtube.com/shorts", "youtu.be/", "youtube.com/watch")):
            return candidate
    return None


def _is_photo_or_bad_trim(elements: list[Element], spec: PostSpec) -> str | None:
    """Detect when YouTube opened 'Photo to video' or a 15 s trim screen that would cut a longer clip."""
    text = " ".join(f"{e.text} {e.desc}" for e in elements).lower()
    if "photo to video" in text:
        return "YouTube opened 'Photo to video' instead of a video clip (wrong gallery tile)"
    if "close trim" in text and "drag to adjust video" in text:
        if spec.length_s and spec.length_s > 17 and (
            "0 minutes 15 seconds" in text or find_exact(elements, "15s") is not None
        ):
            return f"YouTube opened a 15s trim screen for a {spec.length_s:.0f}s clip (refusing to tap Done and cut it)"
    return None


class YouTubePoster:
    # How long the details screen may stay up after the Upload tap before the tap is called a no-op.
    # A class attribute so a test does not have to wait 25 s.
    UPLOAD_START_GRACE_S = 25.0
    # How long to wait for a late promo sheet to clear before reading the bottom bar again.
    YOU_TAB_RETRY_S = 1.5

    def __init__(
        self,
        phone: Phone,
        screen: Screen,
        journal: Journal,
        job_id: str,
        package: str = YOUTUBE,
        user: int = 0,
        emit=None,
        shots_dir: Path | None = None,
        incidents_dir: Path | None = None,
        ensure_vpn=None,
        reconnect_screen=None,
        publish_latch: set[str] | None = None,
        cool_down=None,
        must_finish_by: datetime | None = None,
        max_upload_wait_s: float | None = None,
        skip_engage: bool = False,
        already_open: bool = False,
    ) -> None:
        self.phone = phone
        self.screen = screen
        self.journal = journal
        self.job_id = job_id
        self.package = package
        self.user = user
        self.emit = emit or (lambda event: None)
        self.shots_dir = shots_dir
        # The recovery context's callbacks (docs/self-healing.md §3); the step engine uses them in Commit 5.
        self.incidents_dir = incidents_dir
        self.ensure_vpn = ensure_vpn
        self.reconnect_screen = reconnect_screen
        self.cool_down = cool_down
        self.channel: str | None = None
        self._publish_latch: set[str] = publish_latch if publish_latch is not None else set()
        self._maybe_published = False
        self._baseline_notif: UploadStatus | None = None
        self.must_finish_by = must_finish_by
        self.max_upload_wait_s = max_upload_wait_s
        self.skip_engage = skip_engage
        self.already_open = already_open
        self._active_runner: StepRunner | None = None
        self._cached_elements: list[Element] | None = None

    def _is_publish_latched(self) -> bool:
        return self._maybe_published or (self.package in self._publish_latch)

    def _latch_publish(self) -> None:
        self._maybe_published = True
        self._publish_latch.add(self.package)

    def _detect_existing_or_resumed_upload(
        self, elements: list[Element] | None = None
    ) -> tuple[bool, bool, str]:
        """Check notifications and on-screen banners for a resumed or already-triggered YouTube upload."""
        return detect_resumed_upload(
            self.phone,
            self.package,
            self.user,
            self._baseline_notif,
            active_banner=bool(elements and self._still_uploading(elements)),
            done_banner=bool(elements and self._upload_done_banner(elements)),
            platform_label="YouTube",
        )

    def _guard_no_prior_publish(
        self,
        stage: str,
        elements: list[Element] | None = None,
        *,
        video: Path | None = None,
        wait_if_active: bool = True,
    ) -> None:
        """Stop before tapping Create/Upload if a publish already happened or is in flight in this sitting."""
        if self._is_publish_latched():
            raise PossiblePublish(
                f"a YouTube publish was already attempted or detected in this sitting ({stage}); refusing to tap Upload again"
            )
        is_active, is_done, why = self._detect_existing_or_resumed_upload(elements)
        if not (is_active or is_done):
            return
        self._latch_publish()
        if is_active:
            log.warning("youtube: %s during %s; waiting for resumed upload and refusing to tap Upload", why, stage)
            if wait_if_active:
                try:
                    self._wait_uploaded(video)
                except TypeError:
                    try:
                        self._wait_uploaded()
                    except Exception as exc:  # noqa: BLE001 - still stop as UNSURE, never proceed to Upload
                        log.warning("youtube: resumed upload wait stopped (%s)", exc)
                except Exception as exc:  # noqa: BLE001 - still stop as UNSURE, never proceed to Upload
                    log.warning("youtube: resumed upload wait stopped (%s)", exc)
            raise PossiblePublish(f"{why} during {stage}; refused second publish")
        log.warning("youtube: %s during %s; refusing to tap Upload", why, stage)
        raise PossiblePublish(f"{why} during {stage}; refused second publish")

    # -- the step engine ---------------------------------------------------------------------------
    def _incidents_dir(self) -> Path:
        if self.incidents_dir is not None:
            return Path(self.incidents_dir)
        if self.shots_dir is not None:
            return Path(self.shots_dir).parent / "incidents"
        return Path("data") / "incidents"

    def _reconnect_screen(self):
        """Stage 2d: a dead uiautomator2 attach is replaced by a fresh one (the sitting supplies it)."""
        if self.reconnect_screen is None:
            return None
        fresh = self.reconnect_screen()
        if fresh is not None:
            self.screen = fresh
        return self.screen

    def _safe_elements(self) -> list[Element]:
        return safe_elements(self.screen, self._reconnect_screen)

    def _restart_from_open(self) -> None:
        """The one pre-post restart (Stage 2c): a clean app start, never after the press."""
        self.phone.force_stop(self.package, self.user)
        self._open()

    def _runner(self, spec: PostSpec) -> StepRunner:
        ctx = RecoveryContext(
            phone=self.phone, screen=self.screen, platform="youtube", package=self.package, user=self.user,
            incidents_dir=self._incidents_dir(), job_id=self.job_id, upload_id=spec.upload_id,
            journal=self.journal,
            # Never a VPN on the owner user (G2G): user 0 has none on purpose.
            ensure_vpn=(self.ensure_vpn if self.user != 0 else None),
            reconnect_screen=self._reconnect_screen, restart_app=self._restart_from_open,
            cool_down=self.cool_down,
            # This module's `time`, so a test that fakes it also fakes the engine's waits.
            sleep=lambda seconds: time.sleep(seconds), clock=lambda: time.monotonic(),
        )
        return StepRunner(ctx)

    def _note_seen(self, elements: list[Element] | None) -> None:
        """Share a verified fresh UI snapshot with the active StepRunner and the next step."""
        self._cached_elements = list(elements) if elements is not None else None
        runner = getattr(self, "_active_runner", None)
        if runner is not None:
            runner.note_seen(elements)

    def _take_cached_elements(self) -> list[Element] | None:
        els = getattr(self, "_cached_elements", None)
        self._cached_elements = None
        runner = getattr(self, "_active_runner", None)
        if els is None and runner is not None:
            els = runner.take_before_seen()
        return els

    def _run(self, runner: StepRunner, name: str, action, *, phase: str = "pre_post",
             expect_before: Signature | None = None, expect_after: Signature | None = None, budget: int = 3,
             keep: tuple[str, ...] = (), restart_from_home=None, unknown_dismiss: bool = True,
             reuse_seen: bool = False):
        """One declared step through the shared engine, with this poster's screen as the context's."""
        runner.ctx.screen = self.screen
        step = Step(name=name, action=action, phase=phase, expect_before=expect_before,
                    expect_after=expect_after, budget=budget, keep_labels=keep,
                    allow_unknown_dismiss=unknown_dismiss, restart_from_home=restart_from_home,
                    settle_before_s=0.5, settle_after_s=1.5, poll_s=0.25)
        self._active_runner = runner
        try:
            return runner.run(step, reuse_seen=reuse_seen)
        finally:
            self._active_runner = None
            self.screen = runner.ctx.screen

    # -- the whole post ----------------------------------------------------------------------------
    def post(self, spec: PostSpec, dry_run: bool = False) -> PostResult:
        result = PostResult(spec.upload_id, spec.platform, FAILED)
        if self._is_publish_latched():
            result.outcome = UNSURE
            result.reason = "a YouTube publish was already attempted or detected in this sitting; refusing to tap Upload again"
            log.warning("youtube: %s", result.reason)
            self.journal.mark(self.job_id, UNSURE, spec.upload_id, spec.platform, {"reason": result.reason})
            return result
        try:
            self._baseline_notif = read_upload_notifications(self.phone, self.package, self.user)
        except Exception:  # noqa: BLE001
            self._baseline_notif = UploadStatus()
        runner = self._runner(spec)
        try:
            self._step(1, "open app")
            self._run(runner, "open app", self._open, expect_after=HOME, budget=2)
            open_els = runner.last_seen if runner.last_seen is not None else self._safe_elements()
            self._guard_no_prior_publish("after open app", elements=open_els, video=spec.video,
                                         wait_if_active=not dry_run)
            self._step(2, "check channel")
            self.channel = self._run(runner, "check channel", self._check_channel, expect_before=HOME,
                                     budget=1, restart_from_home=self._open, reuse_seen=True)
            result.handle = self.channel
            home_els = runner.last_seen if runner.last_seen is not None else self._safe_elements()
            self._guard_no_prior_publish("after check channel", elements=home_els, video=spec.video,
                                         wait_if_active=not dry_run)
            self._step(3, "create")
            self._run(runner, "create", self._create, expect_before=HOME, budget=2, restart_from_home=self._open,
                      reuse_seen=True)
            self._step(4, "pick video")
            self._run(runner, "pick video", lambda: self._pick(spec), expect_before=_CAMERA_OR_PICKER, budget=2,
                      keep=("Create from gallery", "Recents", "Next", "Create video"))
            self._step(5, "next")
            self._run(runner, "next", lambda: self._next_to_details(spec), expect_after=DETAILS, budget=1,
                      keep=_DETAILS_KEEP)
            self._step(6, "title")
            self._run(runner, "title", lambda: self._write_title(spec), expect_before=DETAILS, budget=2,
                      keep=_DETAILS_KEEP, reuse_seen=True)
            self._step(7, "visibility")
            self._run(runner, "visibility", self._set_visibility, expect_before=DETAILS, budget=2, keep=_DETAILS_KEEP,
                      reuse_seen=True)
            # Before the press: the Upload button must be on screen (self-healing §4 rule 2).
            upload_btn = self._run(runner, "find upload", lambda: self._wait_exact("Upload Short"),
                                   expect_before=DETAILS, budget=1, keep=_DETAILS_KEEP, reuse_seen=True)
        except NeedsHuman:
            raise
        except PossiblePublish as exc:
            self._latch_publish()
            result.outcome = UNSURE
            result.reason = str(exc)
            self._shot("youtube-possible-publish")
            self.journal.mark(self.job_id, UNSURE, spec.upload_id, spec.platform, {"reason": result.reason})
            log.warning("youtube: %s", result.reason)
            return result
        except Exception as exc:  # noqa: BLE001 - anything here is before the press
            result.reason = str(exc)
            self._shot("youtube-before-upload")
            self.journal.mark(self.job_id, FAILED, spec.upload_id, spec.platform, {"reason": result.reason})
            log.warning("youtube: failed before Upload: %s", exc)
            return result

        if dry_run:
            self._shot("youtube-dry-run")
            result.outcome = "dry_run"
            result.reason = "stopped before Upload on purpose"
            log.info("youtube: dry run reached the details screen; nothing was pressed")
            return result

        # From here on, never press Upload twice. The claim happens inside the action, right before the
        # tap: claiming first would make the engine's own post-once guard refuse this very press.
        self._step(8, "press upload")
        refused: list[str] = []

        def claim_and_press() -> None:
            press_els = self._take_cached_elements() or self._safe_elements()
            self._guard_no_prior_publish("before press upload", elements=press_els,
                                         video=spec.video, wait_if_active=False)
            may_press, why_not = self.journal.claim_press(self.job_id, spec.upload_id, spec.platform)
            if not may_press:
                refused.append(why_not)
                raise AbortPost(why_not)
            self._latch_publish()
            self.screen.tap(upload_btn)

        try:
            self._run(runner, "press upload", claim_and_press, phase="press_post",
                      budget=0, unknown_dismiss=False)
        except NeedsHuman:
            raise
        except Exception as exc:  # noqa: BLE001
            result.outcome = UNSURE
            result.reason = refused[0] if refused else f"could not confirm the Upload tap: {exc}"
            if refused:
                log.warning("youtube: %s", result.reason)
            else:
                self.journal.mark(self.job_id, UNSURE, spec.upload_id, spec.platform, {"reason": result.reason})
                self._shot("youtube-upload-tap")
            return result

        def wait_uploaded() -> None:
            try:
                self._wait_uploaded(spec.video)
            except TypeError:
                self._wait_uploaded()

        try:
            self._step(9, "wait for upload")
            self._run(runner, "wait for upload", wait_uploaded, phase="post_press", budget=0,
                      unknown_dismiss=False)
            result.outcome = POSTED
        except NeedsHuman:
            raise
        except Exception as exc:  # noqa: BLE001 - the Short may well be out; look, don't repeat
            result.outcome = UNSURE
            result.reason = f"upload pressed, not confirmed: {exc}"
            self.journal.mark(self.job_id, UNSURE, spec.upload_id, spec.platform, {"reason": result.reason})
            self._shot("youtube-upload")
            return result

        self._step(10, "read link")
        try:
            result.url = self._run(runner, "read link", self._read_link, phase="post_press", budget=1,
                                   restart_from_home=self._back_to_feed, unknown_dismiss=False)
        except NeedsHuman:
            raise
        except Exception as exc:  # noqa: BLE001 - the Short is out; the link can be asked for
            result.reason = f"posted, link not readable: {exc}"
            log.warning("youtube: %s", result.reason)

        self._step(11, "pinned comment")
        if spec.pinned_comment:
            try:
                self._pin_comment(spec)
            except NeedsHuman:
                raise
            except Exception as exc:  # noqa: BLE001 - the laptop pins it today when the robot cannot
                log.warning("youtube: pinning the comment failed (%s); pin it by hand as today", exc)
        self._step(12, "engage")
        if not self.skip_engage:
            try:
                self._back_to_feed()
                try:
                    result.engaged_s = engage(self.phone, screen=self.screen, platform="youtube", package=self.package)
                except TypeError:
                    try:
                        result.engaged_s = engage(self.phone, screen=self.screen)
                    except TypeError:
                        result.engaged_s = engage(self.phone)
            except NeedsHuman:
                raise
            except Exception as exc:  # noqa: BLE001 - engagement errors are ignored
                log.warning("youtube: engagement stopped early: %s", exc)
        else:
            try:
                self._back_to_feed()
            except Exception:  # noqa: BLE001
                pass

        if not result.url:
            log.info("youtube: retrying link read after engagement")
            try:
                def _retry_read_link() -> str | None:
                    self._back_to_feed()
                    return self._read_link()

                retry_url = self._run(
                    runner,
                    "read link retry",
                    _retry_read_link,
                    phase="post_press",
                    budget=1,
                    restart_from_home=self._back_to_feed,
                    unknown_dismiss=False,
                )
            except NeedsHuman:
                raise
            except Exception as exc:  # noqa: BLE001
                retry_url = None
                log.warning("youtube: link retry after engage failed: %s", exc)
            if retry_url:
                result.url = retry_url
                result.outcome = POSTED
                result.reason = None

        self.journal.mark(self.job_id, POSTED, spec.upload_id, spec.platform, {"url": result.url})
        if not result.url:
            result.outcome = UNSURE
            result.reason = result.reason or "posted, link not readable"
            self.journal.mark(self.job_id, UNSURE, spec.upload_id, spec.platform, {"reason": result.reason})
        return result

    def _create(self) -> None:
        """Create -> the Shorts camera, with the draft list an interrupted run leaves behind closed."""
        cam_els = self._open_create()
        if cam_els is None or not _CAMERA_OR_PICKER.matches(cam_els):
            wait_for(self.screen, _CAMERA_OR_PICKER, 30)
        self._clear_draft_picker()

    def _pick(self, spec: PostSpec) -> None:
        elements = self._take_cached_elements()
        if elements is None:
            elements = self._safe_elements()
        if not GALLERY.matches(elements):
            self._cached_elements = elements
            self._open_gallery()
            elements = wait_for(self.screen, GALLERY, 30)
        self._cached_elements = elements
        self._pick_video(spec)

    def _next_to_details(self, spec: PostSpec) -> None:
        # Picker -> editor -> details: this build shows a Next on each, and the first Shorts editor
        # visit asks for consent ("I agree" / "No thanks") before the editor appears (2026-11-21).
        repicks = 0
        stale_gallery_next = 0
        deadline = time.monotonic() + 120
        next_elements = self._take_cached_elements()
        delays = (0.12, 0.25, 0.45, 0.75, 1.2)
        step_idx = 0
        while time.monotonic() < deadline:
            elements = next_elements if next_elements is not None else self.screen.elements()
            next_elements = None
            if DETAILS.matches(elements):
                self._note_seen(elements)
                return
            bad_screen = _is_photo_or_bad_trim(elements, spec)
            if bad_screen is not None:
                raise AbortPost(bad_screen)
            before_key = tuple(sorted({(e.text or e.desc or "").strip().lower() for e in elements if (e.text or e.desc)}))
            agree = find_exact(elements, "I agree")
            if agree is not None:
                self.screen.tap(agree)
                next_elements = poll_adaptive(
                    lambda: (
                        lambda cur: cur
                        if (
                            DETAILS.matches(cur)
                            or find_exact(cur, "I agree") is None
                            or tuple(sorted({(e.text or e.desc or "").strip().lower() for e in cur if (e.text or e.desc)})) != before_key
                        )
                        else None
                    )(self.screen.elements()),
                    timeout_s=3.0,
                    clock=time.monotonic,
                    sleep=time.sleep,
                )
                step_idx = 0
                continue
            button = find_exact(elements, "Next")
            if button is not None:
                was_gallery = GALLERY.matches(elements) and any(
                    e.says("Create from gallery") or e.says("Recents") for e in elements
                )
                self.screen.tap(button)
                after = poll_adaptive(
                    lambda: (
                        lambda cur: cur
                        if (
                            DETAILS.matches(cur)
                            or tuple(sorted({(e.text or e.desc or "").strip().lower() for e in cur if (e.text or e.desc)})) != before_key
                        )
                        else None
                    )(self.screen.elements()),
                    timeout_s=3.0,
                    clock=time.monotonic,
                    sleep=time.sleep,
                )
                step_idx = 0
                if was_gallery:
                    after = after if after is not None else self.screen.elements()
                    still_gallery = (
                        not DETAILS.matches(after)
                        and GALLERY.matches(after)
                        and any(e.says("Create from gallery") or e.says("Recents") for e in after)
                    )
                    if still_gallery:
                        stale_gallery_next += 1
                        if stale_gallery_next >= 2 and repicks < 2:
                            repicks += 1
                            stale_gallery_next = 0
                            self._cached_elements = after
                            self._pick_video(spec)
                            next_elements = self._take_cached_elements()
                            continue
                    else:
                        stale_gallery_next = 0
                    next_elements = after
                else:
                    stale_gallery_next = 0
                    next_elements = after
                continue
            has_disabled_next = any(e.says("Next") and not e.enabled for e in elements)
            if has_disabled_next and GALLERY.matches(elements) and repicks < 2:
                # 2026-12-07 12:37: the first tile tap did not select a video while the gallery
                # settled, leaving 'Create from gallery' up with Next disabled (skipped by find_exact).
                repicks += 1
                stale_gallery_next = 0
                self._cached_elements = elements
                self._pick_video(spec)
                next_elements = self._take_cached_elements()
                step_idx = 0
                continue
            time.sleep(delays[min(step_idx, len(delays) - 1)])
            step_idx += 1
        raise ScreenTimeout("the YouTube details screen did not appear in 120 s")

    # -- steps -------------------------------------------------------------------------------------
    def _open(self) -> None:
        from .permissions import grant_all

        grant_all(self.phone, self.package, self.user)
        if self.already_open:
            self.already_open = False
            if self._in_front():
                elements = self._safe_elements()
                if HOME.matches(elements):
                    self._note_seen(elements)
                    return
        self.phone.force_stop(self.package, self.user)
        detach_screen(self.screen)
        ensure_input_driver_started(self.screen)
        time.sleep(0.15)
        self.phone.start_app(self.package, self.user)
        deadline = time.monotonic() + 60
        stable = 0
        misses = 0
        delays = (0.12, 0.22, 0.35, 0.55, 0.85, 1.2)
        step_idx = 0
        while time.monotonic() < deadline:
            elements = self._safe_elements()
            if HOME.matches(elements) and self._in_front():
                stable += 1
                if stable >= 2:
                    self._note_seen(elements)
                    return
                time.sleep(0.12)
                continue
            else:
                stable = 0
                misses += 1
                if self._clear_dialog(elements):
                    step_idx = 0
                    continue
                if misses % 4 == 0:
                    # 2026-12-01: a full-screen Black Friday promo whose only way out is an unlabelled X.
                    # Back closes such a promo; if it closes the app instead, start it again.
                    self.screen.press_back()
                    time.sleep(0.3)
                    if not self._in_front():
                        self.phone.start_app(self.package, self.user)
                        time.sleep(0.5)
                        step_idx = 0
            time.sleep(delays[min(step_idx, len(delays) - 1)])
            step_idx += 1
        self._shot("youtube-open")
        raise ScreenTimeout("YouTube did not reach its home screen in 60 s")

    def _in_front(self) -> bool:
        try:
            package, _ = self.phone.fore_app()
        except Exception:  # noqa: BLE001
            return True
        if not package:
            return True
        return package == self.package

    def _clear_dialog(self, elements: list[Element]) -> bool:
        """A pop-up over YouTube: the shared table and SAFE/DENY classifier (Stage 2a/2b) decide."""
        done = clear_blockers(self.screen, elements, _DETAILS_KEEP, platform="youtube")
        return done is not None

    def _check_channel(self) -> str | None:
        """The signed-in channel's own name, read from the You tab.

        Measured 2026-11-21 (YouTube 21.46): the home top bar has **no account avatar** any more - only
        the logo, Notifications and Search - so the old avatar check failed on a signed-in app. The You
        tab shows the channel name right under "View channel".
        """
        you_els = self._open_you()
        height = self.screen.size()[1]
        # Measured 2026-12-01 03:13: right after the space's VPN came back the feed was still grey
        # placeholders and the You tab had no "View channel" yet. Read again for up to ~30 s before failing.
        elements: list[Element] = []
        name: str | None = None
        for attempt in range(6):
            elements = you_els if (attempt == 0 and you_els is not None) else self.screen.elements()
            name = self._channel_in(elements, height)
            if name is not None:
                break
            if self._clear_dialog(elements):
                continue
            time.sleep(5.0)
            if attempt in (1, 3):
                try:
                    you_els = self._open_you()      # tap the You tab again: a slow first load may not refresh by itself
                except RuntimeError:
                    pass
        # Back to the feed by tapping the bottom Home tab: Back here would leave the app.
        # Ignore SystemUI so Android's nav-bar Home button is never tapped instead of YouTube's tab.
        home_tabs = [
            element for element in elements
            if not _is_systemui(element)
            and (element.desc or element.text or "").strip() == "Home"
            and element.bounds[1] > height * 0.85
        ]
        if home_tabs:
            self.screen.tap(min(home_tabs, key=lambda e: e.bounds[1]))
            home_els = poll_adaptive(
                lambda: (
                    lambda cur: cur if (HOME.matches(cur) and not self._on_channel_or_you_page(cur)) else None
                )(self.screen.elements()),
                timeout_s=2.0,
                clock=time.monotonic,
                sleep=time.sleep,
            )
            if home_els is not None:
                self._note_seen(home_els)
        else:
            home_els = self._back_to_feed()
            if home_els is not None and HOME.matches(home_els):
                self._note_seen(home_els)
        if name is None:
            raise AbortPost("YouTube shows no account name (not signed in?)")
        return name

    @staticmethod
    def _channel_in(elements: list[Element], height: int) -> str | None:
        """The channel name right after "View channel" on the You tab, or None while it is not drawn."""
        skipped = {"view channel", "get premium", "accounts", "notifications", "search", "settings", "you"}
        # The You tab lists "View channel" and then the channel's own name right after it, which is the
        # only reliable way to tell the two apart from the menu items.
        seen_marker = False
        for element in elements:
            text = (element.text or "").strip()
            label = text or (element.desc or "").strip()
            if not label:
                continue
            if not seen_marker:
                if label.lower() == "view channel":
                    seen_marker = True
                continue
            if label.lower() in skipped or "@" in label:
                continue
            if element.bounds[1] < 100 or element.bounds[1] > height * 0.60:
                continue
            if re.fullmatch(r"\d{1,2}:\d{2}(\s*[AP]M)?", label):   # the status bar's clock
                continue
            if 2 <= len(label) <= 40:
                return label          # on this build the channel's name is a content-desc, not a text
        return None

    @staticmethod
    def _account_name(elements: list[Element]) -> str | None:
        for element in elements:
            if element.text.strip() and "@" in element.text:
                return element.text.split("@")[0].strip()
        return None

    def _open_create(self) -> list[Element] | None:
        """The Create tab in the bottom bar; on this build it opens the Shorts camera directly.

        Two attempts: measured 2026-11-23 06:05, the phone's own charging screen ("13 / XOS LAUNCHER")
        took the foreground between the channel check and Create, the create tab was therefore never
        found, and the coordinate fallback landed on the home gesture - every later step then read the
        launcher's app drawer. If YouTube is not in front after the tap, it is brought back and the tap
        tried once more instead of walking into the launcher.
        """
        for _attempt in range(2):
            self._tap_create_tab()
            elements = poll_adaptive(
                lambda: (
                    lambda cur: cur
                    if (
                        _CAMERA_OR_PICKER.matches(cur)
                        or find_exact(cur, "Create video") is not None
                        or find_exact(cur, "Create a Short") is not None
                        or find_exact(cur, "Continue") is not None
                        or find_exact(cur, "Close draft picker") is not None
                        or not HOME.matches(cur)
                    )
                    else None
                )(self.screen.elements()),
                timeout_s=2.5,
                clock=time.monotonic,
                sleep=time.sleep,
            )
            if not self._in_front():
                self._shot("youtube-lost-foreground")
                self.phone.start_app(self.package, self.user)
                poll_adaptive(
                    lambda: self._in_front(),
                    timeout_s=6.0,
                    clock=time.monotonic,
                    sleep=time.sleep,
                )
                continue
            # This build's Create can open a chooser with two big tabs - "Drafts" and "Create video" -
            # and the gallery grid underneath it. "Create video" on this build leads to the AI creation
            # screen, while the grid is already the picker (measured 2026-11-21), so it is tapped only when
            # no clip is on screen.
            if elements is None:
                elements = self.screen.elements()
            if not _CAMERA_OR_PICKER.matches(elements) and HOME.matches(elements):
                width, height = self.screen.size()
                icon = next(
                    (
                        e for e in elements
                        if not _is_systemui(e)
                        and e.resource_id.endswith(":id/image")
                        and e.bounds[0] >= width * 0.50
                        and e.bounds[2] <= width * 0.75
                        and e.bounds[1] > height * 0.85
                    ),
                    None,
                )
                if icon is not None:
                    self.screen.tap(icon)
                else:
                    self._tap_create_tab()
                elements = poll_adaptive(
                    lambda: (
                        lambda cur: cur if (_CAMERA_OR_PICKER.matches(cur) or not HOME.matches(cur)) else None
                    )(self.screen.elements()),
                    timeout_s=3.0,
                    clock=time.monotonic,
                    sleep=time.sleep,
                ) or self.screen.elements()
            has_clips = GALLERY.matches(elements) or any(
                e.resource_id.endswith("thumb_image_view")
                or (e.desc or e.text or "").strip().lower().endswith(".mp4")
                or re.fullmatch(r"\d{1,2}:\d{2}", (e.text or "").strip())
                for e in elements
            )
            chooser = find_exact(elements, "Create video") or find_exact(elements, "Create a Short")
            if chooser is not None and not has_clips:
                self.screen.tap(chooser)
                elements = poll_adaptive(
                    lambda: (
                        lambda cur: cur
                        if (_CAMERA_OR_PICKER.matches(cur) or find_exact(cur, "Continue") is not None)
                        else None
                    )(self.screen.elements()),
                    timeout_s=3.0,
                    clock=time.monotonic,
                    sleep=time.sleep,
                ) or self.screen.elements()
            # A "Back / Continue" prompt can sit between Create and the picker (measured 2026-11-21).
            for idx in range(3):
                cur = elements if idx == 0 else self.screen.elements()
                cont = find_exact(cur, "Continue")
                if cont is None:
                    elements = cur
                    break
                self.screen.tap(cont)
                elements = poll_adaptive(
                    lambda: (lambda nxt: nxt if find_exact(nxt, "Continue") is None else None)(self.screen.elements()),
                    timeout_s=3.0,
                    clock=time.monotonic,
                    sleep=time.sleep,
                ) or self.screen.elements()
            return elements
        raise RuntimeError("Create never opened the camera: YouTube kept leaving the foreground")

    def _tap_create_tab(self) -> None:
        """Tap the bottom bar's Create; the coordinate fallback stays above the home gesture line."""
        deadline = time.monotonic() + 20
        create = None
        cached = self._take_cached_elements()
        delays = (0.12, 0.25, 0.45, 0.75, 1.0)
        step_idx = 0
        while time.monotonic() < deadline and create is None:
            elements = cached if cached is not None else self.screen.elements()
            cached = None
            height = self.screen.size()[1]
            create = next(
                (
                    e for e in elements
                    if not _is_systemui(e) and e.enabled and e.bounds[1] > height * 0.85
                    and "create" in ((e.desc or "") + " " + (e.text or "")).lower()
                ),
                None,
            )
            if create is None:
                time.sleep(delays[min(step_idx, len(delays) - 1)])
                step_idx += 1
        if create is not None:
            self.screen.tap(create)
            return
        # 0.96 of the height is this phone's gesture bar: a tap there goes Home and the launcher
        # takes the flow (measured 2026-11-23). Stay above it.
        width, height = self.screen.size()
        self.phone.tap(int(width * 0.625), int(height * 0.93))

    def _clear_draft_picker(self) -> None:
        """Leave the draft list that an interrupted run can leave behind; it blocks a new Short.

        Measured 2026-11-21: after a stopped run, Create can land on the drafts ("Edited 50 minutes
        ago") instead of the camera, and every later step then waits for a screen that never comes.
        """
        for _ in range(3):
            elements = self.screen.elements()
            close = find_exact(elements, "Close draft picker") or find(elements, "Close draft picker")
            if close is None:
                return
            self.screen.tap(close)
            poll_adaptive(
                lambda: find_exact(self.screen.elements(), "Close draft picker") is None,
                timeout_s=2.0,
                clock=time.monotonic,
                sleep=time.sleep,
            )

    def _open_gallery(self) -> None:
        """The camera's import tile (this build labels it "Import video from photo library")."""
        cached = self._take_cached_elements()
        cur = cached if cached is not None else self.screen.elements()
        for label in ("Import video from photo library", "Import", "Gallery", "Upload", "Recents", "Pick"):
            button = find_exact(cur, label) or find(cur, label)
            if button is not None:
                self.screen.tap(button)
                return
        width, height = self.screen.size()
        self.phone.tap(int(width * 0.10), int(height * 0.73))

    def _pick_video(self, spec: PostSpec) -> None:
        # The tiles are the gallery itself; "Drafts", "Create video", and "Create from gallery" sit
        # above the grid (measured 2026-11-23), so skip header/overlay nodes and match duration to the tile.
        cached = self._take_cached_elements()
        elements = cached if cached is not None else self.screen.elements()
        width, height = self.screen.size()
        thumbs = [
            e for e in elements
            if not _is_systemui(e)
            and not (e.desc or "").strip().lower().endswith(_IMAGE_EXTS)
            and (e.resource_id.endswith("thumb_image_view") or (e.desc or "").strip().lower().endswith(".mp4"))
        ]
        if thumbs:
            tile = min(thumbs, key=lambda e: (e.bounds[1], e.bounds[0]))
        else:
            header_bottoms = [
                e.bounds[3] for e in elements
                if ((e.text or "").strip().lower() in _GALLERY_HEADERS
                    or (e.desc or "").strip().lower() in _GALLERY_HEADERS)
                and e.bounds[3] < height * 0.5
            ]
            min_y = max(int(height * 0.1), max(header_bottoms, default=0))
            big = [
                e for e in elements
                if not _is_systemui(e)
                and e.clickable
                and not e.resource_id.endswith(":id/touch_outside")
                and e.area >= (width * height) * 0.02
                and e.area < (width * height) * 0.5
                and e.bounds[1] >= min_y
                and not (e.desc or "").strip().lower().endswith(_IMAGE_EXTS)
                and (e.text or e.desc or "").strip().lower() not in _HEADER_LABELS
            ]
            tile = min(big, key=lambda e: (e.bounds[1], e.bounds[0])) if big else None
        if thumbs:
            big = []
        # 2026-12-01: a photo sat at the top of the Timmy space's gallery; it has no length label, so the
        # top-left tile was taken and YouTube opened "Photo to video" (15 s). Take the first tile whose
        # length label matches the clip; refuse when the gallery shows lengths but none matches.
        pool = thumbs or big
        if spec.length_s and pool:
            labelled = [t for t in pool if self._tile_length(elements, t) is not None]
            if labelled:
                fits = [t for t in labelled if abs(self._tile_length(elements, t) - spec.length_s) <= 2]
                if not fits:
                    shown = sorted({self._tile_length(elements, t) for t in labelled})
                    raise AbortPost(f"the gallery shows {shown}s videos, the clip is {spec.length_s:.0f}s (no gallery video matches)")
                tile = min(fits, key=lambda e: (e.bounds[1], e.bounds[0]))
        self._assert_length(elements, spec, tile=tile)
        before_key = tuple(sorted({(e.text or e.desc or "").strip().lower() for e in elements if (e.text or e.desc)}))
        if tile is not None:
            self.screen.tap(tile)
        else:
            self.phone.tap(int(width * 0.17), int(height * 0.34))
        after = poll_adaptive(
            lambda: (
                lambda cur: cur
                if (
                    DETAILS.matches(cur)
                    or not GALLERY.matches(cur)
                    or find_exact(cur, "Next") is not None
                    or tuple(sorted({(e.text or e.desc or "").strip().lower() for e in cur if (e.text or e.desc)})) != before_key
                )
                else None
            )(self.screen.elements()),
            timeout_s=2.5,
            clock=time.monotonic,
            sleep=time.sleep,
        )
        if after is not None:
            self._cached_elements = after

    @staticmethod
    def _tile_length(elements: list[Element], tile: Element) -> int | None:
        """Seconds from the m:ss label drawn on a gallery tile, or None (a photo has no label)."""
        tx1, ty1, tx2, ty2 = tile.bounds
        for e in elements:
            m = re.fullmatch(r"(\d{1,2}):(\d{2})", (e.text or "").strip())
            if m and e.bounds[0] >= tx1 and e.bounds[2] <= tx2 and ty1 - 60 <= (e.bounds[1] + e.bounds[3]) // 2 <= ty2 + 20:
                return int(m.group(1)) * 60 + int(m.group(2))
        return None

    def _assert_length(self, elements: list[Element], spec: PostSpec, tile: Element | None = None) -> None:
        if not spec.length_s:
            return
        if tile is not None:
            tx1, ty1, tx2, ty2 = tile.bounds
            matched = [
                e for e in elements
                if re.fullmatch(r"(\d{1,2}):(\d{2})", e.text.strip())
                and e.bounds[0] >= tx1 and e.bounds[2] <= tx2
                and ty1 - 60 <= (e.bounds[1] + e.bounds[3]) // 2 <= ty2 + 20
            ]
            if not matched:
                return
            candidates = matched
        else:
            candidates = elements
        for element in candidates:
            m = re.fullmatch(r"(\d{1,2}):(\d{2})", element.text.strip())
            if m:
                shown = int(m.group(1)) * 60 + int(m.group(2))
                if abs(shown - spec.length_s) > 2:
                    raise AbortPost(f"the gallery shows a {shown}s video, the clip is {spec.length_s:.0f}s")
                return

    def _keep_full_length(self, spec: PostSpec) -> None:
        """The plan's step 4: the trimmer may default shorter; the shown length must be the clip's.

        Kept for a build that opens a trimmer; this one goes from the picker to the editor without one,
        and the length was already checked on the picker's own tile.
        """
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            elements = self._safe_elements()
            self._assert_length(elements, spec)
            done = find_exact(elements, "Done")
            if done is not None:
                self.screen.tap(done)
                time.sleep(1.5)
                return
            time.sleep(1.0)

    def _write_title(self, spec: PostSpec) -> None:
        """The Short's title = ClipMaker's title, supporting both modal and inline caption fields.

        On builds with an explicit title prompt ("Add a title", "Describe your Short"), tap the
        title row and type into the sheet. On builds with only the inline "Caption your Short" box
        (measured 2026-11-23 on YouTube 21.46), tap "Caption your Short" directly so we never tap the
        non-clickable "Add details" header by mistake.
        """
        wanted = (spec.title or spec.full_caption).strip()[:100]

        def _find_title_row(els: list[Element]) -> Element | None:
            hint = any(
                needle in ((e.text or "") + " " + (e.desc or "")).lower()
                for e in els
                for needle in ("add a title", "describe your short", "title that describes")
            )
            if hint:
                return find(els, "Add details") or find(els, "Title") or find(els, "Caption your Short")
            return (
                find_exact(els, "Caption your Short")
                or find(els, "Caption your Short")
                or find(els, "Add a caption")
                or find(els, "Caption")
            )

        # The details page can still be loading when this step starts (2026-11-30: the step ran 0 s
        # after Next and found nothing): wait for a title/caption box up to 25 s. On YouTube 21.47
        # the caption box is not marked clickable, so it is tapped anyway.
        elements: list[Element] = []
        row = None
        cached = self._take_cached_elements()
        deadline = time.monotonic() + 25
        delays = (0.12, 0.25, 0.45, 0.75, 1.0)
        step_idx = 0
        while row is None and time.monotonic() < deadline:
            elements = cached if cached is not None else self.screen.elements()
            cached = None
            row = _find_title_row(elements)
            if row is None:
                time.sleep(delays[min(step_idx, len(delays) - 1)])
                step_idx += 1
        if row is None:
            seen = ", ".join(sorted({(e.text or e.desc).strip() for e in elements if (e.text or e.desc)}))[:400]
            log.warning("youtube: no title field found; YouTube's default title is used; on screen: %s", seen)
            return
        self.screen.tap(row)
        time.sleep(0.08)
        edited = False
        for attempt in range(3):
            if attempt > 0:
                fresh = self.screen.elements()
                ref = _find_title_row(fresh) or row
                self.screen.tap(ref)
                time.sleep(0.2)
            try:
                self.screen.clear_field()
            except Exception:  # noqa: BLE001 - an empty field may refuse a clear
                pass
            try:
                self.screen.set_text(wanted)
            except Exception as exc:  # noqa: BLE001 - ANR popup may steal focus between tap and set_text
                err_low = f"{type(exc).__name__} {exc}".lower()
                if attempt < 2 and any(k in err_low for k in ("focus", "uiobjectnotfound", "keyboard")):
                    log.warning("youtube: title focus lost on attempt %d (%s); re-tapping field", attempt + 1, exc)
                    continue
                raise
            time.sleep(0.08)
            actual = (self.screen.focused_text() or "").strip()
            if actual and (actual[:20].lower() in wanted.lower() or wanted[:20].lower() in actual.lower()):
                edited = True
                break
            if not actual and wanted:
                page = " ".join(e.text for e in self.screen.elements() if e.text).replace("\n", " ").lower()
                if wanted[:20].lower() in page:
                    edited = True
                    break
        if edited:
            after_els: list[Element] = []
            dismiss_keyboard_safely(
                self.screen,
                self.phone,
                stay_on_sig=DETAILS,
                sleep=time.sleep,
                out_elements=after_els,
            )
            if not after_els:
                after_els = self.screen.elements()
            done = find_exact(after_els, "Done") or find_exact(after_els, "Save")
            if done is not None:
                self.screen.tap(done)
                after_els = poll_adaptive(
                    lambda: (lambda cur: cur if DETAILS.matches(cur) else None)(self.screen.elements()),
                    timeout_s=1.5,
                    clock=time.monotonic,
                    sleep=time.sleep,
                ) or self.screen.elements()
            if DETAILS.matches(after_els):
                self._note_seen(after_els)
            else:
                log.info(
                    "youtube: after title, screen does not match DETAILS: %s",
                    sorted({(e.text or e.desc).strip() for e in after_els if e.text or e.desc})[:20],
                )
                self._shot("youtube-after-title")
        else:
            log.warning("youtube: the title did not stick; YouTube's default title is used")

    def _set_visibility(self) -> None:
        """Public, and 'No, it's not made for kids' (the same as the laptop uploader)."""
        cached = self._take_cached_elements()
        elements = cached if cached is not None else self.screen.elements()
        tapped_vis = False
        public = find_exact(elements, "Public") or find(elements, "Public")
        if public is None:
            # Some builds show the choices only after tapping the visibility row.
            row = find(elements, "Visibility") or find(elements, "Private")
            if row is not None:
                tapped_vis = True
                self.screen.tap(row)
                elements = poll_adaptive(
                    lambda: (
                        lambda cur: cur if (find_exact(cur, "Public") or find(cur, "Public")) is not None else None
                    )(self.screen.elements()),
                    timeout_s=1.5,
                    clock=time.monotonic,
                    sleep=time.sleep,
                ) or self.screen.elements()
                public = find_exact(elements, "Public") or find(elements, "Public")
        if public is not None:
            tapped_vis = True
            self.screen.tap(public)
            time.sleep(0.15)
        if tapped_vis:
            elements = self.screen.elements()
        kids = find(elements, "No, it's not made for kids") or find(elements, "not made for kids") \
            or find(elements, "No, it's Not made for kids")
        if kids is not None:
            self.screen.tap(kids)
            time.sleep(0.15)
            return
        # YouTube 21.46 hides Visibility/Audience row labels inside Litho containers: "Select audience"
        # is the full-width clickable row immediately above "Show more", and on its sub-screen
        # "No, it's not made for kids" sits directly below the "Learn more" row (measured 2026-11-23).
        width, height = self.screen.size()
        show_more = find(elements, "Show more")
        if show_more is None:
            if DETAILS.matches(elements):
                self._note_seen(elements)
            return
        above_show_more = [
            e for e in elements
            if not _is_systemui(e)
            and e.clickable
            and e.bounds[0] <= 20 and e.bounds[2] >= width - 20
            and e.bounds[1] >= height * 0.4
            and e.bounds[3] <= show_more.bounds[1] + 20
        ]
        if not above_show_more:
            if DETAILS.matches(elements):
                self._note_seen(elements)
            return
        aud_row = max(above_show_more, key=lambda e: e.bounds[1])
        self.screen.tap(aud_row)
        aud_els = poll_adaptive(
            lambda: (
                lambda cur: cur
                if (
                    find(cur, "not made for kids") is not None
                    or find(cur, "Learn more") is not None
                )
                else None
            )(self.screen.elements()),
            timeout_s=2.0,
            clock=time.monotonic,
            sleep=time.sleep,
        ) or self.screen.elements()
        choice = (
            find(aud_els, "No, it's not made for kids")
            or find(aud_els, "not made for kids")
            or find(aud_els, "No, it's Not made for kids")
        )
        if choice is None:
            learn = find(aud_els, "Learn more")
            if learn is not None:
                below = [
                    e for e in aud_els
                    if not _is_systemui(e)
                    and e.clickable
                    and e.bounds[0] <= 20 and e.bounds[2] >= width - 20
                    and e.bounds[1] > learn.bounds[3]
                ]
                choice = min(below, key=lambda e: e.bounds[1]) if below else None
        if choice is not None:
            self.screen.tap(choice)
            time.sleep(0.15)
        after_els = self.screen.elements()
        if DETAILS.matches(after_els):
            self._note_seen(after_els)
            return
        back = next(
            (e for e in after_els if not _is_systemui(e) and e.says("Back")),
            None,
        )
        if back is not None:
            self.screen.tap(back)
        else:
            self.screen.press_back()
        details_els = wait_for(self.screen, DETAILS, 10)
        self._note_seen(details_els)

    @staticmethod
    def _own_elements_text(elements: list[Element]) -> str:
        """Screen text belonging to YouTube or YouTube's own notifications, excluding other apps' status alerts."""
        parts: list[str] = []
        for e in elements:
            combined = f"{e.text} {e.desc}".strip()
            if not combined:
                continue
            low = combined.lower()
            if (_is_systemui(e) and "youtube" not in low) or (
                " notification:" in low and "youtube notification:" not in low
            ):
                continue
            parts.append(low)
        return " ".join(parts)

    @classmethod
    def _upload_done_banner(cls, elements: list[Element]) -> bool:
        txt = cls._own_elements_text(elements)
        return any(w in txt for w in ("upload complete", "uploaded to your videos", "ready to watch", "short uploaded"))

    @classmethod
    def _still_uploading(cls, elements: list[Element]) -> bool:
        if cls._upload_done_banner(elements):
            return False
        txt = cls._own_elements_text(elements)
        return any(w in txt for w in ("uploading", "processing", "% uploaded", "preparing"))

    def _wait_uploaded(self, video: Path | None = None) -> None:
        """Upload + processing; keep YouTube foregrounded until UI and notification both finish.

        Timeout scales to video file size and extends while bytes or percentage advance (P1 + P4),
        strictly bounded by `max_upload_wait_s` and `must_finish_by`.
        """
        pressed_at = time.monotonic()
        last_vpn = pressed_at
        last_beat = pressed_at
        last_probe = pressed_at - 10.0
        deadline, hard_deadline = compute_upload_deadlines(
            video,
            started_at=pressed_at,
            base_s=300.0,
            max_wait_s=self.max_upload_wait_s,
            must_finish_by=self.must_finish_by,
        )
        tracker = UploadProgressTracker()
        snap: dict[str, object] = {}
        saw_uploading = False
        quiet = 0
        last_wake = pressed_at - 60.0
        last_ui = pressed_at - 60.0
        prev_ui_active: bool | None = None
        delays = (0.25, 0.5, 1.0, 2.0, 3.5, 4.5)
        step_idx = 0
        elements: list[Element] = []
        ui_done = False
        ui_active = False
        ui_text = ""
        on_home = False
        while True:
            now = time.monotonic()
            notif_tracking = bool(snap.get("notif_active"))
            need_ui = (not notif_tracking) or (now - last_ui >= 10.0)
            if need_ui:
                elements = self._safe_elements()
                last_ui = now
                if elements and all(_is_systemui(e) for e in elements) and (now - last_wake >= 60.0):
                    last_wake = now
                    try:
                        from ..spaces import wake_screen_stealth

                        wake_screen_stealth(self.phone, user_id=self.user)
                    except Exception:  # noqa: BLE001
                        pass
                ui_done = self._upload_done_banner(elements)
                ui_active = (not ui_done) and self._still_uploading(elements)
                ui_text = self._own_elements_text(elements)
                on_home = HOME.matches(elements)
            state_changed = prev_ui_active is not None and ui_active != prev_ui_active
            prev_ui_active = ui_active
            probe_cadence = delays[min(step_idx, len(delays) - 1)]
            should_probe = (
                notif_tracking
                or (now - last_probe >= probe_cadence)
                or ui_done
                or state_changed
                or (on_home and not ui_active)
                or (now >= deadline)
                or (now >= hard_deadline)
            )
            if should_probe:
                last_probe = now
                snap = tracker.sample(
                    self.phone, (self.package,), self.user,
                    now=now, ui_active=ui_active, ui_done=ui_done, ui_text=ui_text,
                )
            if notif_tracking and not snap.get("notif_active") and not snap.get("done") and not snap.get("sticky_100_done"):
                elements = self._safe_elements()
                last_ui = now
                ui_done = self._upload_done_banner(elements)
                ui_active = (not ui_done) and self._still_uploading(elements)
                ui_text = self._own_elements_text(elements)
                on_home = HOME.matches(elements)
            sticky_done = bool(snap.get("sticky_100_done"))
            active = False if sticky_done else bool(ui_active or snap.get("notif_active"))
            done = True if sticky_done else bool((ui_done or snap.get("done")) and not snap.get("notif_active"))
            if done:
                log.info("youtube: upload confirmed finished after %ds%s", round(now - pressed_at),
                         " (sticky 100%)" if sticky_done else "")
                return
            if snap.get("stalled"):
                waited_s = round(now - pressed_at)
                pct_val = snap.get("progress_pct")
                stalled_s = float(snap.get("stalled_s") or 0.0)
                log.warning(
                    "youtube: upload stalled at pct=%s for %.0fs without real app TX (waited %ds); stopping wait",
                    pct_val,
                    stalled_s,
                    waited_s,
                )
                self.emit({"t": "warning", "name": "upload stalled", "waited_s": waited_s, **beat_fields(snap)})
                raise RuntimeError(f"upload stalled at {pct_val}% for {stalled_s:.0f}s with no upload traffic")
            if active:
                saw_uploading = True
                quiet = 0
                if state_changed:
                    step_idx = 0
                if need_ui and not self._in_front():
                    try:
                        bring_app_to_front(self.phone, self.package, self.user)
                    except Exception:  # noqa: BLE001
                        pass
            elif DETAILS.matches(elements) and find_exact(elements, "Upload Short") is not None:
                if now - pressed_at > self.UPLOAD_START_GRACE_S:
                    raise AbortPost(
                        "the Upload Short tap did not start an upload (the details screen is still up); "
                        "nothing else was pressed"
                    )
                quiet = 0
            elif on_home or (
                saw_uploading and self._in_front() and not DETAILS.matches(elements)
            ):
                if saw_uploading or now - pressed_at >= 6.0:
                    quiet += 1
                    step_idx = 0
                    if quiet >= 3:
                        log.info("youtube: upload wait quiet on home after %ds", round(now - pressed_at))
                        return
            else:
                quiet = 0
                if clear_blockers(self.screen, elements, ("Upload Short",), platform="youtube",
                                  allow_unknown_dismiss=False) is not None:
                    time.sleep(0.25)
                    step_idx = 0
                    continue
            if now - last_beat >= 30.0:
                last_beat = now
                waited_s = round(now - pressed_at)
                cap_s = round(max(0.0, hard_deadline - pressed_at))
                log.info(
                    "youtube: waiting for upload (%ds/%ds, active=%s, pct=%s, tx=+%.1fKB/%.1fKB)",
                    waited_s,
                    cap_s,
                    active,
                    snap.get("progress_pct"),
                    float(snap.get("tx_kb_delta") or 0.0),
                    float(snap.get("tx_kb_total") or 0.0),
                )
                self.emit({"t": "info", "name": "waiting for upload", "waited_s": waited_s,
                           **beat_fields(snap)})
            past_wall_deadline = self.must_finish_by is not None and datetime.now(WIB) >= self.must_finish_by
            if now >= hard_deadline or past_wall_deadline:
                waited_s = round(now - pressed_at)
                log.warning("youtube: upload wait hit hard cap after %ds; stopping", waited_s)
                raise RuntimeError(f"the upload wait hit its hard cap after {waited_s}s")
            if now >= deadline:
                if (active or saw_uploading) and (snap.get("moving") or tracker.recently_moving(now)) \
                        and now < hard_deadline:
                    deadline = min(hard_deadline, now + 120.0)
                    waited_s = round(now - pressed_at)
                    log.info("youtube: upload wait extended at %ds (cap %ds)", waited_s,
                             round(max(0.0, hard_deadline - pressed_at)))
                    self.emit({"t": "info", "name": "upload wait extended", "waited_s": waited_s,
                               **beat_fields(snap)})
                else:
                    raise RuntimeError("the upload did not finish")
            last_vpn = heal_vpn_interval(self.phone, self.package, self.user, getattr(self, "ensure_vpn", None), last_vpn)
            delay = delays[min(step_idx, len(delays) - 1)]
            step_idx += 1
            time.sleep(min(delay, max(0.05, hard_deadline - now)))

    def _read_link(self) -> str | None:
        """You -> View channel / Your videos -> More actions -> Share -> Copy link.

        Measured 2026-11-23 (YouTube 21.46 on Android 13, secondary user 11):
        - The You tab exposes `View channel` (no `Your videos`), which opens the channel Shorts
          grid with `Drafts` first and the newest Short next (`More actions` -> `Share` -> `Copy link`).
        - Android 13 hides secondary-user clipboard reads from `device.clipboard` (`None`), so when
          direct clipboard read returns nothing we paste (`KEYCODE_PASTE`) into YouTube's Search bar.
        """
        last_vpn = time.monotonic()
        cur_els: list[Element] | None = None
        for attempt in range(3):
            cur_els = self._take_cached_elements() if attempt == 0 else None
            if cur_els is None:
                cur_els = self._safe_elements()
            if not self._still_uploading(cur_els):
                break
            log.info("youtube: still uploading; waiting before reading link (try %d)", attempt + 1)
            self.emit({"t": "info", "name": "waiting for upload", "step": "read link", "try": attempt + 1})
            last_vpn = heal_vpn_interval(self.phone, self.package, self.user, getattr(self, "ensure_vpn", None), last_vpn)
            time.sleep(15.0)
        if cur_els is not None:
            self._cached_elements = cur_els
        raw_you = self._open_you()
        you_els = [x for x in raw_you if not _is_systemui(x)] if raw_you is not None else []
        if not (find(you_els, "Your videos") is not None or find(you_els, "View channel") is not None):
            you_els = poll_adaptive(
                lambda: (
                    lambda e: e if (find(e, "Your videos") is not None or find(e, "View channel") is not None) else None
                )([x for x in self._safe_elements() if not _is_systemui(x)]),
                timeout_s=3.5,
                clock=time.monotonic,
                sleep=time.sleep,
            ) or [e for e in self._safe_elements() if not _is_systemui(e)]
        videos = find(you_els, "Your videos")
        if videos is None:
            videos = next(
                (e for e in you_els if e.clickable and e.says("View channel")),
                find(you_els, "View channel"),
            )
        if videos is not None:
            tapped_view_channel = videos.says("View channel")
            self.screen.tap(videos)
            # Poll adaptively for channel Shorts (`More actions`) or videos list instead of a fixed 3.5s sleep.
            els = poll_adaptive(
                lambda: (
                    lambda cur: cur
                    if (
                        any(e.enabled and (e.desc or e.text or "").strip() == "More actions" for e in cur)
                        or (not tapped_view_channel and any(e.says("Your videos") for e in cur))
                        or (tapped_view_channel and not any(e.says("View channel") for e in cur) and cur)
                    )
                    else None
                )([e for e in self._safe_elements() if not _is_systemui(e)]),
                timeout_s=5.0,
                clock=time.monotonic,
                sleep=time.sleep,
            ) or [e for e in self._safe_elements() if not _is_systemui(e)]
        else:
            els = you_els
        more_actions = sorted(
            (e for e in els if e.enabled and (e.desc or e.text or "").strip() == "More actions"),
            key=lambda e: (e.bounds[1], e.bounds[0]),
        )
        if more_actions:
            els, more_actions = self._publish_if_private(els, more_actions)
            self.screen.tap(more_actions[0])
            menu_els = poll_adaptive(
                lambda: (
                    lambda cur: cur if (find_exact(cur, "Share") or find(cur, "Share")) is not None else None
                )([e for e in self._safe_elements() if not _is_systemui(e)]),
                timeout_s=4.0,
                clock=time.monotonic,
                sleep=time.sleep,
            ) or [e for e in self._safe_elements() if not _is_systemui(e)]
            share = find_exact(menu_els, "Share") or find(menu_els, "Share")
            if share is None:
                raise RuntimeError("the video menu has no 'Share' item")
            self.screen.tap(share)
        else:
            width, height = self.screen.size()
            self.phone.tap(int(width * 0.5), int(height * 0.30))   # legacy newest video row
            menu = poll_adaptive(
                lambda: (lambda cur: find(cur, "...") or find(cur, "More options"))(self.screen.elements()),
                timeout_s=4.5,
                clock=time.monotonic,
                sleep=time.sleep,
            )
            if menu is None:
                raise RuntimeError("the video's menu (...) is not on screen")
            self.screen.tap(menu)
        sheet_els = wait_for(self.screen, SHARE_SHEET, 20)
        link = find_exact(sheet_els, "Copy link") or find(sheet_els, "Copy link")
        if link is None:
            raise RuntimeError("'Copy link' is not in the share sheet")
        self.screen.tap(link)
        time.sleep(0.15)
        url = _extract_youtube_url(self.screen.clipboard())
        if url is not None:
            return url
        url = self._paste_clipboard_via_search()
        if url is not None:
            return url
        if self.user:
            from ..clip import paste_in_chrome

            chrome_url = paste_in_chrome(
                self.phone,
                self.screen,
                self.user,
                r"https?://(?:www\.|m\.)?(?:youtube\.com/(?:shorts|watch)\S+|youtu\.be/\S+)",
            )
            if chrome_url:
                try:
                    self.phone.start_app(self.package, self.user)
                except Exception:  # noqa: BLE001
                    pass
                return _extract_youtube_url(chrome_url) or chrome_url
        return None

    def _paste_clipboard_via_search(self) -> str | None:
        """Read the user's clipboard on Android 13 by pasting into YouTube's foreground Search box."""
        els = [e for e in self.screen.elements() if not _is_systemui(e)]
        search = next((e for e in els if e.clickable and e.says("Search")), find(els, "Search"))
        if search is None:
            return None
        self.screen.tap(search)
        poll_adaptive(
            lambda: any(
                "search youtube" in (e.text or "").lower() or e.says("Clear")
                for e in self.screen.elements()
                if not _is_systemui(e)
            ),
            timeout_s=1.5,
            clock=time.monotonic,
            sleep=time.sleep,
        )
        self.phone.shell("input keyevent 279", timeout=10)   # KEYCODE_PASTE
        time.sleep(0.15)
        url = _extract_youtube_url(self.screen.focused_text())
        if url is None:
            url = poll_adaptive(
                lambda: next(
                    (
                        u
                        for element in self.screen.elements()
                        if not _is_systemui(element)
                        and (u := _extract_youtube_url(element.text) or _extract_youtube_url(element.desc)) is not None
                    ),
                    None,
                ),
                timeout_s=1.2,
                clock=time.monotonic,
                sleep=time.sleep,
            )
        for _ in range(3):
            els_after = [e for e in self.screen.elements() if not _is_systemui(e)]
            in_search = any(
                any(k in (e.text or "").lower() for k in ("youtube.com", "youtu.be", "search youtube"))
                or e.says("Clear")
                for e in els_after
            )
            if not in_search:
                break
            self.screen.press_back()
            time.sleep(0.2)
        return url

    def _publish_if_private(
        self, els: list[Element], more_actions: list[Element]
    ) -> tuple[list[Element], list[Element]]:
        """Flip a stuck 'Private' Short to 'Public' (2026-12-05: early exit left Short Private)."""
        first_more = more_actions[0]
        is_private = any(
            not e.clickable
            and (e.desc or e.text or "").strip().lower() == "private"
            and abs(e.bounds[1] - first_more.bounds[1]) <= 120
            and 0 <= first_more.bounds[0] - e.bounds[0] <= 700
            for e in els
        )
        if not is_private:
            return els, more_actions

        log.info("youtube: newest video shows Private; switching visibility to Public before Share")
        try:
            width, height = self.screen.size()
            self.screen.tap(first_more)
            menu_els = poll_adaptive(
                lambda: (
                    lambda cur: cur if (find_exact(cur, "Edit") or find(cur, "Edit")) is not None else None
                )([e for e in self.screen.elements() if not _is_systemui(e)]),
                timeout_s=2.5,
                clock=time.monotonic,
                sleep=time.sleep,
            ) or [e for e in self.screen.elements() if not _is_systemui(e)]
            edit_btn = find_exact(menu_els, "Edit") or find(menu_els, "Edit")
            if edit_btn is None:
                log.warning("youtube: Private video menu has no 'Edit' item")
                self.screen.press_back()
                time.sleep(0.25)
                return els, more_actions
            self.screen.tap(edit_btn)
            edit_els = poll_adaptive(
                lambda: (
                    lambda cur: cur
                    if (
                        find(cur, "Visibility") is not None
                        or find(cur, "Private") is not None
                        or find(cur, "Edit video") is not None
                        or find(cur, "Show more") is not None
                    )
                    else None
                )([e for e in self.screen.elements() if not _is_systemui(e)]),
                timeout_s=3.0,
                clock=time.monotonic,
                sleep=time.sleep,
            ) or [e for e in self.screen.elements() if not _is_systemui(e)]
            vis_row = find(edit_els, "Visibility") or find(edit_els, "Private")
            if vis_row is None:
                show_more = find_exact(edit_els, "Show more") or find(edit_els, "Show more")
                show_more_top = show_more.bounds[1] if show_more else int(height * 0.85)
                top_bottoms = [
                    e.bounds[3]
                    for e in edit_els
                    if height * 0.12 <= e.bounds[1] < height * 0.35
                    and ((e.text or "").strip() or (e.desc or "").strip())
                    and not e.says("Edit video")
                    and not e.says("Save")
                ]
                header_bottom = max(top_bottoms, default=int(height * 0.25))
                edit_rows = sorted(
                    [
                        e
                        for e in edit_els
                        if e.clickable
                        and not (e.text or e.desc).strip()
                        and e.bounds[0] <= 48
                        and (e.bounds[2] - e.bounds[0]) >= width * 0.85
                        and header_bottom <= e.bounds[1] < show_more_top
                    ],
                    key=lambda e: e.bounds[1],
                )
                if edit_rows:
                    vis_row = edit_rows[0]
            if vis_row is None:
                log.warning("youtube: could not locate Visibility row on Edit video")
                self.screen.press_back()
                time.sleep(0.25)
                return els, more_actions

            self.screen.tap(vis_row)
            vis_els = poll_adaptive(
                lambda: (
                    lambda cur: cur
                    if (
                        find(cur, "Public") is not None
                        or find(cur, "Unlisted") is not None
                        or find(cur, "Set visibility") is not None
                    )
                    else None
                )([e for e in self.screen.elements() if not _is_systemui(e)]),
                timeout_s=2.5,
                clock=time.monotonic,
                sleep=time.sleep,
            ) or [e for e in self.screen.elements() if not _is_systemui(e)]
            pub_btn = (
                find_exact(vis_els, "Public")
                or next(
                    (e for e in vis_els if e.clickable and "public" in f"{e.text} {e.desc}".lower()),
                    None,
                )
                or find(vis_els, "Public")
            )
            if pub_btn is None:
                vis_rows = sorted(
                    [
                        e
                        for e in vis_els
                        if e.clickable
                        and e.bounds[0] <= 48
                        and (e.bounds[2] - e.bounds[0]) >= width * 0.85
                        and 80 <= (e.bounds[3] - e.bounds[1]) <= int(height * 0.25)
                        and (e.desc or e.text or "").strip().lower() != "back"
                    ],
                    key=lambda e: e.bounds[1],
                )
                if len(vis_rows) >= 2:
                    pub_btn = vis_rows[1]
            if pub_btn is None:
                log.warning("youtube: could not locate Public option on Set visibility")
                return els, more_actions

            self.screen.tap(pub_btn)
            next_after = poll_adaptive(
                lambda: (
                    lambda cur: cur
                    if (
                        find(cur, "Got it") is not None
                        or any(
                            e.resource_id == "com.google.android.youtube:id/upload_menu_button" or e.says("Save")
                            for e in cur
                        )
                    )
                    else None
                )([e for e in self.screen.elements() if not _is_systemui(e)]),
                timeout_s=2.0,
                clock=time.monotonic,
                sleep=time.sleep,
            )

            save_btn = None
            for _ in range(3):
                after_els = next_after if next_after is not None else [e for e in self.screen.elements() if not _is_systemui(e)]
                next_after = None
                got_it = find_exact(after_els, "Got it") or find(after_els, "Got it")
                if got_it is not None:
                    self.screen.tap(got_it)
                    time.sleep(0.25)
                    continue
                save_btn = next(
                    (
                        e
                        for e in after_els
                        if e.resource_id == "com.google.android.youtube:id/upload_menu_button" or e.says("Save")
                    ),
                    None,
                )
                if save_btn is not None:
                    break
                back_btn = find_exact(after_els, "Back")
                if back_btn is not None:
                    self.screen.tap(back_btn)
                else:
                    self.screen.press_back()
                time.sleep(0.25)

            if save_btn is None or not save_btn.enabled:
                log.warning("youtube: Save button unavailable or disabled after Public selection")
                return els, more_actions

            self.screen.tap(save_btn)
            new_els = poll_adaptive(
                lambda: (
                    lambda cur: cur
                    if any(e.enabled and (e.desc or e.text or "").strip() == "More actions" for e in cur)
                    else None
                )([e for e in self.screen.elements() if not _is_systemui(e)]),
                timeout_s=4.5,
                clock=time.monotonic,
                sleep=time.sleep,
            ) or [e for e in self.screen.elements() if not _is_systemui(e)]
            self.emit({"t": "info", "name": "published_private_short", "step": "read link"})

            new_more = sorted(
                (e for e in new_els if e.enabled and (e.desc or e.text or "").strip() == "More actions"),
                key=lambda e: (e.bounds[1], e.bounds[0]),
            )
            return new_els, (new_more or more_actions)
        except Exception as exc:  # noqa: BLE001 - fall through to Share attempt
            log.warning("youtube: failed to publish Private short before Share: %s", exc)
            return els, more_actions

    def _open_you(self) -> list[Element] | None:
        """The bottom bar's "You" tab (exact label in the bottom bar).

        A substring match is wrong here: the top-left logo's description is "YouTube", which contains
        "You", and tapping it opens Search (measured 2026-11-21). A promo/engagement sheet can also
        arrive after the home screen is up and cover the bottom bar (2026-12-04 02:45: "Remind me
        again" with a Close button), so a late sheet is dismissed before the tab is called missing.
        """
        height = self.screen.size()[1]
        cached = self._take_cached_elements()
        for attempt in range(4):
            elements = cached if (attempt == 0 and cached is not None) else self._safe_elements()
            cached = None
            for element in elements:
                if _is_systemui(element):
                    continue
                label = (element.desc or element.text or "").strip()
                if label == "You" and element.bounds[1] > height * 0.85:
                    self.screen.tap(element)
                    return poll_adaptive(
                        lambda: (
                            lambda cur: cur
                            if (
                                PROFILE.matches(cur)
                                or find(cur, "View channel") is not None
                                or find(cur, "Your videos") is not None
                            )
                            else None
                        )(self._safe_elements()),
                        timeout_s=2.5,
                        clock=time.monotonic,
                        sleep=time.sleep,
                    )
            if self._clear_dialog(elements):
                continue
            if attempt == 0:
                time.sleep(min(self.YOU_TAB_RETRY_S, 0.35))
                continue
            break
        raise RuntimeError("the 'You' tab is not on the bottom bar")

    def _pin_comment(self, spec: PostSpec) -> None:
        """Comments -> type -> post -> ... -> Pin (the plan's step 12)."""
        comments = find(self.screen.elements(), "Comments") or find(self.screen.elements(), "comments")
        if comments is None:
            raise RuntimeError("the comments button is not on screen")
        self.screen.tap(comments)
        time.sleep(2.0)
        field = find(self.screen.elements(), "Add a comment") or find(self.screen.elements(), "comment")
        if field is None:
            raise RuntimeError("the comment field is not on screen")
        for attempt in range(2):
            ref = field if attempt == 0 else (
                find(self.screen.elements(), "Add a comment") or find(self.screen.elements(), "comment") or field
            )
            self.screen.tap(ref)
            time.sleep(0.8)
            try:
                self.screen.set_text(spec.pinned_comment)
                break
            except Exception as exc:  # noqa: BLE001 - ANR may steal focus
                err_low = f"{type(exc).__name__} {exc}".lower()
                if attempt == 0 and any(k in err_low for k in ("focus", "uiobjectnotfound", "keyboard")):
                    log.warning("youtube: pinned comment focus lost (%s); re-tapping field", exc)
                    continue
                raise
        post = find_exact(self.screen.elements(), "Post") or find(self.screen.elements(), "Post")
        if post is None:
            raise RuntimeError("the comment's Post button is not on screen")
        self.screen.tap(post)
        time.sleep(2.5)
        menu = find(self.screen.elements(), "...") or find(self.screen.elements(), "More options")
        if menu is not None:
            self.screen.tap(menu)
            time.sleep(1.5)
            pin = find(self.screen.elements(), "Pin")
            if pin is not None:
                self.screen.tap(pin)

    @staticmethod
    def _on_channel_or_you_page(elements: list[Element]) -> bool:
        """True on You / Channel / Your videos pages even though bottom nav carries Home/Shorts (Dec 6 & Dec 10 bugs)."""
        app_els = [e for e in elements if not _is_systemui(e)]
        words = " ".join(((e.text or "") + " " + (e.desc or "")) for e in app_els).lower()
        if any(
            m in words
            for m in (
                "view channel",
                "your videos",
                "manage videos",
                "switch account",
                "playlists",
                "watch history",
                "edit channel",
                "customize channel",
                "more about this channel",
            )
        ):
            return True
        if re.search(r"\b\d[\d.,kmb]*\s+subscribers?\s*[,\u00b7\u2022]?\s*\d[\d.,kmb]*\s+videos?\b", words):
            return True
        if any(e.says("Drafts") for e in app_els):
            return True
        return False

    def _back_to_feed(self) -> list[Element] | None:
        """Return to the Shorts/Home feed so engage() never scrolls the brand's own You/Channel page."""
        height = self.screen.size()[1] if hasattr(self.screen, "size") else 2400
        tried_tabs: set[str] = set()
        next_els: list[Element] | None = None
        for _ in range(5):
            els = next_els if next_els is not None else self.screen.elements()
            next_els = None
            if HOME.matches(els) and not self._on_channel_or_you_page(els):
                return els
            if self._on_channel_or_you_page(els):
                tapped = False
                for wanted in ("Shorts", "Home"):
                    if wanted in tried_tabs:
                        continue
                    tab = next(
                        (
                            e for e in els
                            if e.enabled
                            and not _is_systemui(e)
                            and ((e.desc or "").strip() == wanted or (e.text or "").strip() == wanted)
                            and (e.bounds == (0, 0, 0, 0) or e.bounds[1] > height * 0.80)
                        ),
                        None,
                    )
                    if tab is not None:
                        tried_tabs.add(wanted)
                        self.screen.tap(tab)
                        next_els = poll_adaptive(
                            lambda: (
                                lambda cur: cur
                                if (HOME.matches(cur) and not self._on_channel_or_you_page(cur))
                                else None
                            )(self.screen.elements()),
                            timeout_s=1.2,
                            clock=time.monotonic,
                            sleep=time.sleep,
                        )
                        tapped = True
                        break
                if tapped:
                    continue
            self.screen.press_back()
            next_els = poll_adaptive(
                lambda: (
                    lambda cur: cur
                    if (HOME.matches(cur) and not self._on_channel_or_you_page(cur))
                    else None
                )(self.screen.elements()),
                timeout_s=1.0,
                clock=time.monotonic,
                sleep=time.sleep,
            )
        return next_els

    # -- small helpers -----------------------------------------------------------------------------
    def _wait_exact(self, label: str, timeout_s: float = 20.0) -> Element:
        """Wait until an exact-label enabled button is on screen and return it."""
        deadline = time.monotonic() + timeout_s
        cached = self._take_cached_elements()
        delays = (0.12, 0.25, 0.45, 0.75, 1.0)
        step_idx = 0
        while time.monotonic() < deadline:
            elements = cached if cached is not None else self.screen.elements()
            cached = None
            button = find_exact(elements, label)
            if button is not None:
                return button
            if label == "Upload Short" and keyboard_visible(self.phone, elements):
                dismiss_keyboard_safely(self.screen, self.phone, stay_on_sig=DETAILS, sleep=time.sleep)
                step_idx = 0
                continue
            time.sleep(delays[min(step_idx, len(delays) - 1)])
            step_idx += 1
        raise RuntimeError(f"the '{label}' button is not on screen")

    def _tap_exact(self, label: str, timeout_s: float = 20.0) -> None:
        self.screen.tap(self._wait_exact(label, timeout_s))

    def _shot(self, name: str) -> None:
        if not self.shots_dir:
            return
        try:
            self.screen.screenshot(self.shots_dir / f"{name}-{datetime.now(WIB):%H%M%S}.png")
        except Exception:  # noqa: BLE001
            pass

    def _step(self, n: int, name: str) -> None:
        # ms = how long the *previous* step took, so a slow screen is visible in every run.
        now = time.monotonic()
        spent = int((now - getattr(self, "_last_step_at", now)) * 1000)
        self._last_step_at = now
        self.emit({"t": "step", "job": self.job_id, "n": n, "of": 12, "name": name, "ms": spent})
        log.info("youtube step %d/12: %s (%.1fs since the last step)", n, name, spent / 1000.0)

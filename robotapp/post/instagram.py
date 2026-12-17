"""Instagram: one Reel, from the phone's own app (PLAN section 6.5).

The order is the plan's: open the app and check the account, + -> REEL -> the newest video (with a
length check) -> Next -> the caption -> Share. The journal is written *before* the Share tap; after
it nothing is ever pressed twice - a problem becomes "unsure" and the robot looks for the post.

Honest note: these signatures follow the plan's description of Instagram's screens. No Instagram
account exists on the robot phone yet, so they have not been checked against the real app; the
first real Instagram account provides the fixtures (tests/test_fixtures.py then guards them).
"""

from __future__ import annotations

import logging
import re
import time
from datetime import datetime
from pathlib import Path

from .. import gates
from ..adb import Phone
from ..engage import engage
from ..errors import AbortPost, NeedsHuman, NonRecoverableStop
from ..journal import FAILED, POSTED, PRESSED, UNSURE, Journal
from ..recovery import (
    CAPTCHA_WORDS,
    CODE_WORDS,
    PASSWORD_WORDS,
    RecoveryContext,
    Step,
    StepRunner,
    detect_non_recoverable,
    screen_words,
)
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
    trace_foreign_front,
    FirstPostExpired,
    PossiblePublish,
    PostResult,
    PostSpec,
    PosterFlowMixin,
    RecoveryBlocked,
    bring_app_to_front,
    detach_screen,
    detect_resumed_upload,
    dismiss_keyboard_safely,
    ensure_input_driver_started,
    heal_vpn_interval,
    keyboard_visible,
    poll_adaptive,
    poll_elements,
    poll_screen_change,
)

log = logging.getLogger("robotapp")

INSTAGRAM = "com.instagram.android"

_HOME_KEEP = ("For you", "Home Feed", "Your story", "Home", "Profile", "Create")
_PICKER_KEEP = ("Select", "Gallery", "Recents", "Next", "New post", "REEL", "Preview", "Cancel")
_EDITOR_KEEP = ("Next", "Edit", "Trim", "Audio", "Write a caption", "Add a caption", "Share", "New post", "Cancel")
_CAPTION_KEEP = ("Write a caption", "Add a caption", "Share", "Next")

# The feed's own tabs mark the feed; "Search" is on the nav bar of every screen (the scripted test
# caught the flow believing it was home while still on the profile).
HOME = Signature(
    "instagram home",
    # Feed markers only. "Following" is NOT one: a profile page shows "0 following" and an earlier
    # version of this signature made the profile look like the feed, so the flow never went back and
    # never found the create button (measured 2026-11-20).
    any_of=("For you", "Home Feed", "Your story", "reels tray container"),
)
LOGIN = Signature("instagram login", any_of=("Log in", "Log in with Facebook", "Sign up"))
PROFILE = Signature("instagram profile", any_of=("Edit profile", "Followers", "Following", "Posts"))
_HANDLE_PROFILE = Signature(
    "instagram profile handle",
    any_of=("Edit profile", "Share profile", "Followers", "Posts"),
    none_of=("Your story", "Home Feed", "Instagram Home Feed", "For you"),
)
_PROFILE_HANDLE = re.compile(r"@?[a-z0-9._]{1,30}", re.I | re.ASCII)
REEL_CAMERA = Signature("instagram reel camera", any_of=("REEL", "POST", "Preview", "Gallery"))
GALLERY = Signature("instagram gallery", any_of=("Select", "Gallery", "Recents", "Next"))
# A Reels feed says "Original audio" and a profile says "Edit profile": neither is the editor.
EDITOR = Signature("instagram editor", any_of=("Next", "Edit", "Trim", "Audio"),
                   none_of=("Your story", "Home Feed", "Edit profile", "Share profile"))
# Only the caption field's own hint marks the share screen. "Caption"/"Share" alone are wrong here:
# the editor has a "Captions" (subtitles) button, which matched and sent the caption into nothing
# (measured 2026-11-21).
CAPTION = Signature("instagram caption", any_of=("Write a caption", "Add a caption"))
SHARED = Signature("instagram shared", any_of=("Your reel has been shared", "Reel shared", "Your reel was shared"))
SHARE_SHEET = Signature("instagram share sheet", any_of=("Copy link", "Share to", "Copy", "Links"))
_EDITOR_OR_CAPTION = Signature("instagram editor or caption", any_of=("Next", "Edit", "Write a caption", "Share"))
_CAMERA_OR_PICKER = Signature(
    "instagram camera or picker",
    any_of=("REEL", "POST", "Preview", "Gallery", "Select", "Recents", "Next", "New post"),
)


OLD_LINK_SLACK_S = 15 * 60   # the shortcode's time is the upload's start, a little before Share


def _instagram_link(value: str | None) -> str | None:
    """The clipboard text when it is an Instagram link (Reel codes are case-sensitive: never change it)."""
    if value and "https://" in value and "instagram.com" in value:
        return value.strip()
    return None
_B64 = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"
_IG_EPOCH_MS = 1314220021721


def shortcode_time(url: str) -> float | None:
    """Unix time a reel/post was made, from its shortcode (media id >> 23 = ms since Instagram's epoch)."""
    m = re.search(r"instagram\.com/(?:[^/]+/)?(?:reel|reels|p|tv)/([A-Za-z0-9_-]{6,})", url or "")
    if not m:
        return None
    n = 0
    for ch in m.group(1)[:11]:
        n = n * 64 + _B64.index(ch)
    return ((n >> 23) + _IG_EPOCH_MS) / 1000.0


class InstagramPoster(PosterFlowMixin):
    def __init__(
        self,
        phone: Phone,
        screen: Screen,
        journal: Journal,
        job_id: str,
        package: str = INSTAGRAM,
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
        # The recovery context's callbacks (docs/self-healing.md §3); the step engine uses them in Commit 6.
        self.incidents_dir = incidents_dir
        self.ensure_vpn = ensure_vpn
        self.reconnect_screen = reconnect_screen
        self.cool_down = cool_down
        self.handle: str | None = None
        self.sound_added = False
        self.auto_login = None
        self._auto_login_tried = False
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
        """Check notifications and on-screen banners for a resumed or already-triggered Instagram upload."""
        return detect_resumed_upload(
            self.phone,
            self.package,
            self.user,
            self._baseline_notif,
            active_banner=bool(elements and self._still_uploading(elements)),
            done_banner=bool(elements and SHARED.matches(elements)),
            platform_label="Instagram",
        )

    def _guard_no_prior_publish(
        self,
        stage: str,
        elements: list[Element] | None = None,
        *,
        video: Path | None = None,
        wait_if_active: bool = True,
    ) -> None:
        """Stop before tapping Create/Share if a publish already happened or is in flight in this sitting."""
        if self._is_publish_latched():
            raise PossiblePublish(
                f"an Instagram publish was already attempted or detected in this sitting ({stage}); refusing to tap Share again"
            )
        is_active, is_done, why = self._detect_existing_or_resumed_upload(elements)
        if not (is_active or is_done):
            return
        self._latch_publish()
        if is_active:
            log.warning("instagram: %s during %s; waiting for resumed upload and refusing to tap Share", why, stage)
            if wait_if_active:
                try:
                    self._wait_shared(video=video)
                except TypeError:
                    try:
                        self._wait_shared()
                    except Exception as exc:  # noqa: BLE001 - still stop as UNSURE, never proceed to Share
                        log.warning("instagram: resumed upload wait stopped (%s)", exc)
                except Exception as exc:  # noqa: BLE001 - still stop as UNSURE, never proceed to Share
                    log.warning("instagram: resumed upload wait stopped (%s)", exc)
            raise PossiblePublish(f"{why} during {stage}; refused second publish")
        log.warning("instagram: %s during %s; refusing to tap Share", why, stage)
        raise PossiblePublish(f"{why} during {stage}; refused second publish")

    # -- the step engine ---------------------------------------------------------------------------
    def _incidents_dir(self) -> Path:
        if self.incidents_dir is not None:
            return Path(self.incidents_dir)
        if self.shots_dir is not None:
            return Path(self.shots_dir).parent / "incidents"
        return Path("data") / "incidents"

    def _restart_from_open(self) -> None:
        """The one pre-post restart (Stage 2c): a clean app start, never after the press."""
        self.phone.force_stop(self.package, self.user)
        self._open()

    def _runner(self, spec: PostSpec) -> StepRunner:
        ctx = RecoveryContext(
            phone=self.phone, screen=self.screen, platform="instagram", package=self.package, user=self.user,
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
        self._begin_link_scope(spec)
        self._expect_handle = spec.expect_handle
        self._auto_login_tried = False
        result = PostResult(spec.upload_id, spec.platform, FAILED)
        if self._is_publish_latched():
            result.outcome = UNSURE
            result.reason = "an Instagram publish was already attempted or detected in this sitting; refusing to tap Share again"
            log.warning("instagram: %s", result.reason)
            self.journal.mark(self.job_id, UNSURE, spec.upload_id, spec.platform, {"reason": result.reason})
            return result
        try:
            spec.check_recovery_flag()
        except RecoveryBlocked as exc:
            result.outcome, result.reason = FAILED, str(exc)
            log.warning("instagram: refused before open (%s)", exc)
            self.journal.mark(self.job_id, FAILED, spec.upload_id, spec.platform, {"reason": result.reason})
            return result
        try:
            self._baseline_notif = read_upload_notifications(self.phone, self.package, self.user)
        except Exception:  # noqa: BLE001
            self._baseline_notif = UploadStatus()
        runner = self._runner(spec)
        try:
            self._step(1, "open app")
            self._run(runner, "open app", self._open, expect_after=HOME, budget=2, keep=_HOME_KEEP)
            # Every guard read is a brand-new screen read (risk 1, 2026-12-12 review): never `runner.last_seen`.
            open_els = self._safe_elements()
            self._guard_no_prior_publish("after open app", elements=open_els, video=spec.video,
                                         wait_if_active=not dry_run)
            self._step(2, "check account")
            self.handle = self._run(runner, "check account", self._handle, expect_before=HOME, budget=1,
                                    keep=_HOME_KEEP, restart_from_home=self._open, reuse_seen=True)
            result.handle = self.handle
            home_els = self._safe_elements()
            self._guard_no_prior_publish("after check account", elements=home_els, video=spec.video,
                                         wait_if_active=not dry_run)
            self._step(3, "create")
            self._run(runner, "create", self._open_reel_camera, expect_before=HOME, expect_after=_CAMERA_OR_PICKER,
                      budget=2, keep=_PICKER_KEEP, restart_from_home=self._open, reuse_seen=True)
            self._step(4, "pick video")
            self._run(runner, "pick video", lambda: self._pick(spec), expect_before=_CAMERA_OR_PICKER, budget=2,
                      keep=_PICKER_KEEP, reuse_seen=True)
            self._step(5, "editor")
            self._run(runner, "editor", lambda: self._editor_to_caption(spec), expect_after=CAPTION, budget=2,
                      keep=_EDITOR_KEEP)
            self._step(6, "caption")
            self._run(runner, "caption", lambda: self._write_caption(spec), expect_before=CAPTION, budget=2,
                      keep=_CAPTION_KEEP, reuse_seen=True)
            # Before the press: the Share button must be found and enabled (self-healing §4 rule 2).
            share_btn = self._run(runner, "find share", lambda: (self._vpn_gate(), self._find_share())[1],
                                  expect_before=CAPTION, budget=1,
                                  keep=_CAPTION_KEEP, unknown_dismiss=False)
        except NeedsHuman:
            raise
        except PossiblePublish as exc:
            self._latch_publish()
            result.outcome = UNSURE
            result.reason = str(exc)
            self._shot("instagram-possible-publish")
            self.journal.mark(self.job_id, UNSURE, spec.upload_id, spec.platform, {"reason": result.reason})
            log.warning("instagram: %s", result.reason)
            return result
        except Exception as exc:  # noqa: BLE001 - anything here is before the press
            result.reason = str(exc)
            self._shot("instagram-before-share")
            self.journal.mark(self.job_id, FAILED, spec.upload_id, spec.platform, {"reason": result.reason})
            log.warning("instagram: failed before Share: %s", exc)
            return result

        if dry_run:
            self._shot("instagram-dry-run")
            result.outcome = "dry_run"
            result.reason = "stopped before Share on purpose"
            log.info("instagram: dry run reached the caption screen; nothing was pressed")
            return result

        # From here on, never press Share twice. The claim happens inside the action, right before the
        # tap: claiming first would make the engine's own post-once guard refuse this very press.
        self._step(7, "press share")
        refused: list[str] = []
        pressed_at_box: list[float] = []

        def claim_and_press() -> None:
            # Risk 1: a fresh read right before the guard and the Share tap, never a cached snapshot.
            press_els = self._fresh_elements()
            self._guard_no_prior_publish("before press share", elements=press_els,
                                         video=spec.video, wait_if_active=False)
            spec.check_first_post()
            spec.check_recovery_flag()
            may_press, why_not = self.journal.claim_press(self.job_id, spec.upload_id, spec.platform)
            if not may_press:
                refused.append(why_not)
                raise AbortPost(why_not)
            self._latch_publish()
            pressed_at_box.append(time.time())
            self.screen.tap(share_btn)
            if self.shots_dir is not None:
                poll_elements(self.screen, lambda els: not CAPTION.matches(els), timeout_s=0.8)
                self._shot("instagram-after-share-tap")
            else:
                time.sleep(0.1)

        try:
            self._run(runner, "press share", claim_and_press, phase="press_post",
                      budget=0, unknown_dismiss=False)
        except NeedsHuman:
            raise
        except (FirstPostExpired, RecoveryBlocked) as exc:
            result.outcome, result.reason = FAILED, str(exc)
            return result
        except Exception as exc:  # noqa: BLE001
            result.outcome = UNSURE
            result.reason = refused[0] if refused else f"could not confirm the Share tap: {exc}"
            if refused:
                log.warning("instagram: %s", result.reason)
            else:
                self.journal.mark(self.job_id, UNSURE, spec.upload_id, spec.platform, {"reason": result.reason})
                self._shot("instagram-share-tap")
            return result
        pressed_at = pressed_at_box[0] if pressed_at_box else time.time()

        try:
            self._step(8, "wait for shared")
            self._run(runner, "wait for shared", lambda: self._wait_shared(video=spec.video), phase="post_press", budget=0,
                      unknown_dismiss=False)
            result.outcome = POSTED
        except NeedsHuman:
            raise
        except Exception as exc:  # noqa: BLE001 - the post may well be out; look, don't repeat
            result.outcome = UNSURE
            result.reason = f"share pressed, not confirmed: {exc}"
            self.journal.mark(self.job_id, UNSURE, spec.upload_id, spec.platform, {"reason": result.reason})
            self._shot("instagram-shared")
            return result

        self._step(9, "read link")
        try:
            result.url, result.reason = self._run(
                runner,
                "read link",
                lambda: self._read_new_link(pressed_at),
                phase="post_press",
                budget=1,
                restart_from_home=self._back_to_feed,
                unknown_dismiss=False,
            )
        except NeedsHuman:
            raise
        except Exception as exc:  # noqa: BLE001 - the post is out; the link can be asked for
            result.url, result.reason = None, f"posted, link not readable: {exc}"
            log.warning("instagram: %s", result.reason)
        result.sound = "trending" if self.sound_added else None

        self._step(10, "engage")
        if not self.skip_engage or not result.url:
            try:
                self._back_to_feed()
                try:
                    result.engaged_s = engage(self.phone, screen=self.screen, platform="instagram", package=self.package)
                except TypeError:
                    try:
                        result.engaged_s = engage(self.phone, screen=self.screen)
                    except TypeError:
                        result.engaged_s = engage(self.phone)
            except NeedsHuman:
                raise
            except Exception as exc:  # noqa: BLE001 - engagement errors are ignored
                log.warning("instagram: engagement stopped early: %s", exc)
        else:
            try:
                self._back_to_feed()
            except Exception:  # noqa: BLE001
                pass

        if not result.url:
            log.info("instagram: retrying link read after engagement")
            try:
                def _retry_read_link() -> tuple[str | None, str | None]:
                    self._back_to_feed()
                    return self._read_new_link(pressed_at, tries=2, wait_s=15.0)

                retry_url, retry_reason = self._run(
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
                retry_url, retry_reason = None, f"posted, link not readable: {exc}"
            if retry_url:
                result.url = retry_url
                result.reason = None
            elif retry_reason:
                result.reason = retry_reason

        self.journal.mark(self.job_id, POSTED, spec.upload_id, spec.platform, {"url": result.url})
        if not result.url:
            result.outcome = UNSURE
            result.reason = result.reason or "posted, link not readable"
            self.journal.mark(self.job_id, UNSURE, spec.upload_id, spec.platform, {"reason": result.reason})
        return result

    # -- steps -------------------------------------------------------------------------------------
    def _pick(self, spec: PostSpec) -> None:
        # Instagram 456 lands straight on the post picker ("New post" + the video tiles), so the
        # gallery button does not exist there; older builds show the reel camera first, whose
        # gallery button is at the bottom left.
        elements = self._take_cached_elements()
        if elements is None:
            elements = self.screen.elements()
        on_picker = (
            any(
                (e.text or "").strip() in ("New post", "New reel")
                or "Video thumbnail" in (e.desc or "")
                for e in elements
            )
            or (find(elements, "Recents") is not None and find_exact(elements, "Select") is not None)
        )
        if not on_picker:
            self._cached_elements = elements
            self._open_gallery()
            elements = wait_for(self.screen, GALLERY, 30)
        elif not GALLERY.matches(elements):
            elements = wait_for(self.screen, GALLERY, 30)
        self._cached_elements = elements
        self._pick_video(spec)

    def _editor_to_caption(self, spec: PostSpec) -> None:
        self._add_sound_if_asked(spec)
        missing_next = 0
        repicks = 0
        next_elements = self._take_cached_elements()
        for _ in range(8):
            elements = self._screen_past_sheets(initial_elements=next_elements)
            next_elements = None
            if CAPTION.matches(elements):
                self._note_seen(elements)
                return
            next_button = self._find_next(elements)
            if next_button is None:
                if self._is_play_install_sheet(elements):
                    self._dismiss_play_install_sheet(elements, attempt=1)
                    continue
                if any((e.text or "").strip().lower().startswith("processing") for e in elements):
                    # [NFP] 2026-12-14 bench: "Processing..." lasts up to ~45 s over the VPN; the old 0.7 s wait left
                    # the editor and the retry started from the feed. Wait for it to end.
                    next_elements = poll_elements(
                        self.screen,
                        lambda cur: cur if not any((e.text or "").strip().lower().startswith("processing") for e in cur) else None,
                        timeout_s=45.0,
                        reconnect=self._reconnect_screen,
                        fallback_last=True,
                    )
                    continue
                if clear_blockers(self.screen, elements, _EDITOR_KEEP, platform="instagram"):
                    continue
                has_disabled_next = any(
                    ((e.text or "").strip().lower().startswith("next") or (e.desc or "").strip().lower().startswith("next"))
                    and not e.enabled
                    for e in elements
                )
                on_gallery = GALLERY.matches(elements) or any(
                    (e.text or "").strip() in ("New post", "New reel", "Recents") for e in elements
                )
                if has_disabled_next and on_gallery and repicks < 2:
                    repicks += 1
                    log.info("instagram: Next is disabled on gallery; re-picking video (try %d)", repicks)
                    self._cached_elements = elements
                    self._pick_video(spec)
                    next_elements = self._take_cached_elements()
                    continue
                words = {(e.text or "").strip() for e in elements}
                if {"Browse", "Saved"} <= words or "Recommended for you" in words:
                    self.screen.press_back()
                    time.sleep(0.35)
                    continue
                if missing_next < 2 and not HOME.matches(elements):
                    missing_next += 1
                    time.sleep(0.35)
                    continue
                log.info(
                    "instagram: editor has no Next; on screen: %s",
                    sorted({(e.text or e.desc).strip() for e in elements if e.text or e.desc})[:20],
                )
                self._shot("instagram-editor-miss")
                return
            missing_next = 0
            self.screen.tap(next_button)
            next_elements = poll_screen_change(self.screen, elements, match_fn=CAPTION.matches, timeout_s=3.5)

    def _add_sound_if_asked(self, spec: PostSpec) -> None:
        """Section 6.6: trending audio from the editor; if it fails, post without it."""
        if spec.sound != "trending":
            return
        from .. import sound

        added = sound.add_sound(self.screen, "instagram")
        self.sound_added = added
        if added:
            log.info("instagram: trending audio added")
            return
        if spec.sound_required:
            raise AbortPost("trending audio is required but could not be added")
        log.warning("instagram: no audio could be added; posting without it")

    def _open(self, *, allow_saved_chooser: bool = True) -> None:
        from .base import dismiss_system_shade_or_keyguard, wake_if_asleep
        from .permissions import grant_all

        wake_if_asleep(self.phone, user=self.user)

        grant_all(self.phone, self.package, self.user)   # no permission dialogs mid-flow (2026-11-30)
        if self.already_open:
            self.already_open = False
            if self._in_front():
                elements = self._safe_elements()
                if HOME.matches(elements):
                    self._dismiss_popups(elements)
                    self._note_seen(elements)
                    return
        self.phone.force_stop(self.package, self.user)
        detach_screen(self.screen)
        ensure_input_driver_started(self.screen)
        time.sleep(0.15)
        self.phone.start_app(self.package, self.user)
        deadline = time.monotonic() + 90
        stable = 0
        shade_tries = 0
        home_taps = 0
        away = 0
        self._chooser_taps = 0
        delays = (0.12, 0.22, 0.35, 0.55, 0.85, 1.2)
        step_idx = 0
        while time.monotonic() < deadline:
            elements = self._safe_elements()
            if not HOME.matches(elements) and shade_tries < 3 and dismiss_system_shade_or_keyguard(
                self.phone, elements, user=self.user, package=self.package
            ):
                shade_tries += 1
                stable = 0
                step_idx = 0
                time.sleep(0.5)
                continue
            try:
                fore_pkg, _fore_user = self.phone.fore_app()
            except Exception:  # noqa: BLE001
                fore_pkg = ""
            words = screen_words(elements)
            if any(w in words for w in CAPTCHA_WORDS):
                raise NonRecoverableStop("a human check (CAPTCHA / puzzle / selfie) is on screen", scope="brand", kind="captcha")
            if any(w in words for w in PASSWORD_WORDS):
                raise NonRecoverableStop("a password prompt is on screen", scope="brand", kind="password")
            if any(w in words for w in CODE_WORDS):
                raise NonRecoverableStop("a verification code is asked for", scope="brand", kind="2fa")
            if not HOME.matches(elements):
                try:
                    focus_low = (getattr(self.phone, "focused_window", lambda: "")() or "").lower()
                except Exception:  # noqa: BLE001
                    focus_low = ""
                if "challengeactivity" in focus_low or "checkpoint" in focus_low:
                    raise NonRecoverableStop("app challenge/checkpoint screen is in front", scope="brand", kind="captcha")
            if not allow_saved_chooser:
                if self._is_saved_profile_chooser(elements):
                    raise AbortPost("Instagram is on saved-profile chooser (treated as logged out in read-only check)")
            elif self._handle_saved_profile_chooser(elements):
                stable = 0
                step_idx = 0
                continue
            if LOGIN.matches(elements):
                if callable(getattr(self, "auto_login", None)) and not self._auto_login_tried:
                    self._auto_login_tried = True
                    log.info("instagram: LOGIN screen detected; attempting auto_login")
                    self.emit({"t": "info", "name": "auto_login", "step": "open"})
                    if self.auto_login():
                        deadline = max(deadline, time.monotonic() + 45.0)
                        stable = 0
                        step_idx = 0
                        continue
                raise AbortPost("Instagram is logged out (a login must run before posting)")
            if self._clear_dialog_if_permission(elements):
                step_idx = 0
                continue
            if not HOME.matches(elements):
                if clear_blockers(self.screen, elements, _HOME_KEEP, platform="instagram"):
                    step_idx = 0
                    continue
            in_front = (not fore_pkg) or (fore_pkg == self.package)
            if not in_front:
                away += 1
                if away >= 2:
                    self.screen.press_back()
                    time.sleep(0.25)
                    self.phone.start_app(self.package, self.user)
                    time.sleep(0.5)
                    away = 0
                    step_idx = 0
                    continue
            else:
                away = 0
            if HOME.matches(elements) and in_front:
                stable += 1
                if stable >= 2:
                    self._dismiss_popups(elements)
                    self._note_seen(elements)
                    return
                time.sleep(0.12)
                continue
            else:
                stable = 0
                if home_taps < 2:
                    self._cached_elements = elements
                    if self._tap_nav("Home"):
                        home_taps += 1
                        time.sleep(0.35)
                        step_idx = 0
                        continue
                self._clear_dialog(elements)
            time.sleep(delays[min(step_idx, len(delays) - 1)])
            step_idx += 1
        self._shot("instagram-open")
        raise ScreenTimeout("Instagram did not reach its home screen in 90 s")

    @staticmethod
    def _is_saved_profile_chooser(elements: list[Element]) -> bool:
        markers = ("Use another profile", "Log into another account", "Log in to another account")
        return any(find(elements, m) is not None for m in markers) or (
            find(elements, "Create new account") is not None
            and not LOGIN.matches(elements)
            and find(elements, "Password") is None
        )

    def _handle_saved_profile_chooser(self, elements: list[Element]) -> bool:
        """Auto-continue past Meta's one-tap saved profile chooser when it matches the expected handle.

        2026-12-05: Instagram in Space 12 opened on 'timmyclips92 / Continue / Use another profile /
        Create new account' (neither HOME nor LOGIN). Over the US proxy, Meta Bloks swaps 'Continue'
        for a spinner while keeping the other links visible, so never fail just because Continue is absent.
        """
        if not self._is_saved_profile_chooser(elements):
            return False
        btn = (
            next((e for e in elements if e.enabled and e.clickable and e.says("Continue")), None)
            or find_exact(elements, "Continue")
            or next(
                (
                    e for e in elements
                    if e.enabled
                    and (
                        (e.text or "").strip().lower().startswith("continue as ")
                        or (e.desc or "").strip().lower().startswith("continue as ")
                    )
                ),
                None,
            )
        )
        if btn is None or getattr(self, "_chooser_taps", 0) >= 2:
            return False
        expected = (getattr(self, "_expect_handle", "") or "").strip().lstrip("@").lower()
        if expected:
            from ..warmup.seed_steer import norm_handle_strict

            want = norm_handle_strict(expected)
            ignore = {
                "", "continue", "use another profile", "create new account",
                "log into another account", "log in to another account", "meta",
                "meta logo", "instagram from meta", "back", "home", "overview",
                "settings", "k/s", "...",
            }
            cands: list[str] = []
            for e in elements:
                if e.resource_id.startswith("com.android.systemui:"):
                    continue
                for raw in (e.text, e.desc):
                    s = (raw or "").strip()
                    if not s:
                        continue
                    low = s.lower()
                    if " notification:" in low or low in ignore or low.endswith(", profile photo"):
                        continue
                    if low.startswith("continue as "):
                        s = s[len("continue as "):].strip()
                        low = s.lower()
                    if re.fullmatch(r"\d+(?:[.,]\d+)?(?:\s*[kmg]?/s)?|\d{1,2}:\d{2}(?:\s*[ap]m)?", low):
                        continue
                    if 2 <= len(s) <= 40:
                        cands.append(s)
            if not cands or not any(norm_handle_strict(c) == want for c in cands):
                shown = repr(cands[0]) if cands else "no visible handle"
                raise NonRecoverableStop(
                    f"Instagram chooser shows {shown}, expected @{want}",
                    scope="brand",
                    kind="logged_out",
                )
        self._chooser_taps = getattr(self, "_chooser_taps", 0) + 1
        log.info("instagram: tapping Continue on saved-profile chooser")
        self.screen.tap(btn)
        poll_elements(
            self.screen,
            lambda cur: HOME.matches(cur) or LOGIN.matches(cur) or find(cur, "Password") is not None,
            timeout_s=20.0,
            delays=(0.15, 0.3, 0.5, 0.8, 1.2, 1.5),
        )
        return True

    def _in_front(self) -> bool:
        try:
            package, _ = self.phone.fore_app()
        except Exception:  # noqa: BLE001
            return True
        if not package:
            return True
        if package != self.package:
            trace_foreign_front(self.phone, package, self.package, "(instagram)")
        return package == self.package

    def _clear_dialog(self, elements: list[Element]) -> bool:
        done = clear_blockers(self.screen, elements, _HOME_KEEP, platform="instagram")
        return done is not None

    def _clear_dialog_if_permission(self, elements: list[Element]) -> bool:
        """The system permission dialog sits over Instagram (so it is not "in front"): close it first."""
        if not any(
            any(
                phrase in (e.text or "").lower()
                for phrase in ("send you notifications", "allow notifications", "turn on notifications", "while using the app")
            )
            for e in elements
        ):
            return False
        return self._clear_dialog(elements)

    def _dismiss_popups(self, elements: list[Element]) -> None:
        self._clear_dialog(elements)

    def _handle(self) -> str | None:
        """The @handle on the profile tab, so a wrong account is caught before anything is posted.

        Returns to the feed afterwards: the create button is on the feed's bottom bar, and a profile
        page also has tabs that match 'Reel' (the bug the scripted test caught).
        """
        try:
            if not self._tap_nav("Profile"):
                return self._own_story_handle(self.screen.elements())
            elements = wait_for(self.screen, _HANDLE_PROFILE, 20)
        except ScreenTimeout:
            return self._own_story_handle(self.screen.elements())

        height = self.screen.size()[1]
        titles = {
            title for e in elements if e.resource_id == f"{INSTAGRAM}:id/action_bar_title"
            and e.bounds[1] < height * 0.25
            and _PROFILE_HANDLE.fullmatch(title := (e.text or e.desc).strip())
        }
        handles = titles or {
            text for e in elements if e.bounds[1] < height * 0.25
            and (text := e.text.strip()).startswith("@") and _PROFILE_HANDLE.fullmatch(text)
        }
        handle = next(iter(handles)) if len(handles) == 1 else None
        feed_els = self._back_to_feed(initial_elements=elements)
        if feed_els is not None and HOME.matches(feed_els) and not self._on_profile_page(feed_els):
            self._note_seen(feed_els)
            if not handles:
                return self._own_story_handle(feed_els)
        return handle

    @staticmethod
    def _own_story_handle(elements: list[Element]) -> str | None:
        """Read the handle attached to the own-story label in the Home story tray."""
        tray = next(
            (e for e in elements if e.resource_id == f"{INSTAGRAM}:id/reels_tray_container" and e.area),
            None,
        )
        if tray is None:
            return None
        left, top, right, bottom = tray.bounds
        own_labels = {
            e.bounds for e in elements if e.resource_id == f"{INSTAGRAM}:id/username" and e.says("Your story")
            and e.area and left <= e.center[0] < right and top <= e.center[1] < bottom
        }
        if len(own_labels) != 1:
            return None
        label_left, label_top, label_right, _ = next(iter(own_labels))
        label_center = (label_left + label_right) // 2
        handles = set()
        for e in elements:
            x1, y1, x2, y2 = e.bounds
            if (
                e.resource_id != f"{INSTAGRAM}:id/avatar_image_view" or not e.area
                or not left <= x1 <= label_center <= x2 <= right or not top <= y1 < y2 <= label_top
            ):
                continue
            match = re.fullmatch(r"([a-z0-9._]{1,30})['’]s story(?:,.*)?", e.desc.strip(), re.I | re.ASCII)
            if match:
                handles.add(match[1].lower())
        return next(iter(handles)) if len(handles) == 1 else None

    def _tap_nav(self, label: str) -> bool:
        """Tap a bottom-bar item by its exact label (the bottom bar only, like TikTok's)."""
        width, height = self.screen.size()
        want_profile = label.strip().lower() == "profile"
        cached = self._take_cached_elements()
        cur = cached if cached is not None else self.screen.elements()
        for element in cur:
            # Never Android's own navigation bar: its "Home" leaves the app for the launcher (2026-11-30).
            if element.resource_id.startswith("com.android.systemui:"):
                continue
            if element.enabled and element.bounds[1] >= height * 0.85 and (
                element.says(label)
                or (want_profile and element.resource_id.endswith(":id/profile_tab"))
            ):
                self.screen.tap(element)
                return True
        return False

    def _open_reel_camera(self) -> None:
        """Home first (a profile's own Reels tab also matches 'Reel'), then create and its REEL tab.

        Instagram 456 on this phone has **no "+" in the bottom bar**: the create action is the
        top-left button, described "Create a post, story, reel or live video" (measured 2026-11-20).
        Both placements are tried, so an older build keeps working.
        """
        home_els = self._take_cached_elements()
        for attempt in range(4):
            cur = home_els if (attempt == 0 and home_els is not None) else self.screen.elements()
            if HOME.matches(cur):
                home_els = cur
                break
            self.screen.press_back()
            time.sleep(0.25)
            home_els = None
        if home_els is None:
            home_els = self.screen.elements()
        if any(e.says("Edit profile") or e.says("Share profile") for e in home_els):
            if self._tap_nav("Home"):
                time.sleep(0.8)
                home_els = self.screen.elements()
        width, height = self.screen.size()
        create = None
        for element in home_els:
            desc = (element.desc or "").strip()
            text = (element.text or "").strip()
            if not element.enabled:
                continue
            top_or_bottom = element.bounds[1] < height * 0.25 or element.bounds[1] >= height * 0.85
            if top_or_bottom and (
                desc.startswith("Create a post, story, reel")
                or desc.lower() in ("create", "create new")
                or text.lower() in ("create", "create new")
                or text == "+"
                or element.resource_id.endswith(":id/profile_header_create_button")
            ):
                create = element
                break
        if create is None:
            raise RuntimeError("no create button (neither the top-left action nor a bottom-bar +)")
        self.screen.tap(create)
        # Either a REEL tab appears in a sheet, or the post picker opens at once (IG 456, measured
        # 2026-11-21: tapping the top-left Create goes straight to "New post" with the newest video
        # already selected - there is no REEL tab anywhere in that flow).
        deadline = time.monotonic() + 20
        delays = (0.08, 0.15, 0.25, 0.45, 0.75, 1.0)
        step_idx = 0
        while time.monotonic() < deadline:
            elements = self._safe_elements()
            fresh = find_exact(elements, "Start new video") or find(elements, "Start new")
            if fresh is not None:
                self.screen.tap(fresh)
                time.sleep(0.3)
                step_idx = 0
                continue
            sheet_els = [
                e for e in elements
                if not e.resource_id.endswith((":id/clips_tab", ":id/profile_tab_icon_view"))
            ]
            reel = find_exact(sheet_els, "REEL") or find(sheet_els, "Reel")
            if reel is not None and reel.bounds[1] > height * 0.5:
                self.screen.tap(reel)
                return
            if GALLERY.matches(elements) or REEL_CAMERA.matches(elements):
                self._note_seen(elements)
                return
            time.sleep(delays[min(step_idx, len(delays) - 1)])
            step_idx += 1
        raise RuntimeError("the create action opened neither a REEL tab nor the post picker")

    def _open_gallery(self) -> None:
        """The gallery button sits at the bottom left of the camera."""
        cached = self._take_cached_elements()
        cur = cached if cached is not None else self.screen.elements()
        for label in ("Gallery", "Recents", "All photos"):
            button = find_exact(cur, label) or find(cur, label)
            if button is not None:
                self.screen.tap(button)
                return
        width, height = self.screen.size()
        self.phone.tap(int(width * 0.10), int(height * 0.72))

    @staticmethod
    def _shown_lengths(elements: list[Element]) -> list[int]:
        out: list[int] = []
        for e in elements:
            m = re.fullmatch(r"(\d{1,2}):(\d{2})", (e.text or "").strip())
            if m:
                out.append(int(m.group(1)) * 60 + int(m.group(2)))
                continue
            desc = (e.desc or "").strip()
            if "video thumbnail" in desc.lower():
                for dm in re.finditer(r"(?<!\d)(\d{1,2}):(\d{2})(?!\d|\s*(?:am|pm)\b)", desc, re.I):
                    out.append(int(dm.group(1)) * 60 + int(dm.group(2)))
        return out

    @staticmethod
    def _tile_length(elements: list[Element], tile: Element) -> int | None:
        tx1, ty1, tx2, ty2 = tile.bounds
        for e in elements:
            m = re.fullmatch(r"(\d{1,2}):(\d{2})", (e.text or "").strip())
            if m and tx1 <= e.center[0] <= tx2 and ty1 <= e.center[1] <= ty2:
                return int(m.group(1)) * 60 + int(m.group(2))
        for dm in re.finditer(r"(?<!\d)(\d{1,2}):(\d{2})(?!\d|\s*(?:am|pm)\b)", (tile.desc or "").strip(), re.I):
            return int(dm.group(1)) * 60 + int(dm.group(2))
        return None

    def _selected_length(self, elements: list[Element]) -> int | None:
        sel = next((e for e in elements if (e.desc or "").strip().startswith("Selected Video thumbnail")), None)
        if sel is not None:
            found = self._tile_length(elements, sel)
            if found is not None:
                return found
        shown = self._shown_lengths(elements)
        return shown[0] if len(shown) == 1 else None

    def _wait_after_tile_tap(self, before_elements: list[Element], timeout_s: float = 2.5) -> list[Element] | None:
        """Wait adaptively for Instagram to advance from the gallery or enable Next after tapping a tile."""
        cur = poll_screen_change(
            self.screen,
            before_elements,
            match_fn=lambda els: CAPTION.matches(els)
            or (self._find_next(els) is not None and not any((e.text or "").strip() == "New reel" for e in els)),
            timeout_s=timeout_s,
        )
        if cur is not None:
            self._cached_elements = cur
        return cur

    def _pick_video(self, spec: PostSpec) -> None:
        cached = self._take_cached_elements()
        elements = cached if cached is not None else self.screen.elements()
        if any((e.desc or "").strip().startswith("Selected Video thumbnail") for e in elements):
            if not spec.length_s:
                self._cached_elements = elements
                return
            sel_len = self._selected_length(elements)
            if sel_len is None or abs(sel_len - spec.length_s) <= 2:
                self._cached_elements = elements
                return
            unselected = sorted(
                [e for e in elements if (e.desc or "").strip().startswith("Unselected Video thumbnail")],
                key=lambda e: (e.bounds[1], e.bounds[0]),
            )
            matching = [t for t in unselected if (tl := self._tile_length(elements, t)) is not None and abs(tl - spec.length_s) <= 2]
            candidates = matching + [t for t in unselected if t not in matching][:4]
            for tile in candidates:
                self.screen.tap(tile)
                after = poll_elements(
                    self.screen,
                    lambda cur: cur if (sl := self._selected_length(cur)) is not None and abs(sl - spec.length_s) <= 2 else None,
                    timeout_s=1.5,
                )
                if after is not None:
                    self._cached_elements = after
                    return
                elements = self.screen.elements()
                sel_len = self._selected_length(elements)
            raise AbortPost(f"the gallery shows a {sel_len}s video, the clip is {spec.length_s:.0f}s")
        width, height = self.screen.size()
        thumbs = [e for e in elements if "video thumbnail" in (e.desc or "").lower()]
        skip = ("template", "draft", "camera", "photo")
        big = [e for e in elements if e.clickable and e.area >= (width * height) * 0.02 and e.bounds[1] > height * 0.1
               and not any(w in ((e.text or "") + " " + (e.desc or "")).lower() for w in skip)]
        pool = thumbs or big
        if spec.length_s and pool:
            labelled = [(t, self._tile_length(elements, t)) for t in pool]
            labelled = [(t, tl) for t, tl in labelled if tl is not None]
            if labelled:
                fits = [t for t, tl in labelled if abs(tl - spec.length_s) <= 2]
                if not fits:
                    shown = sorted({tl for _, tl in labelled})
                    raise AbortPost(f"the gallery shows {shown}s videos, the clip is {spec.length_s:.0f}s")
                chosen = min(fits, key=lambda e: (e.bounds[1], e.bounds[0]))
                self.screen.tap(chosen)
                after = self._wait_after_tile_tap(elements, timeout_s=2.5)
                if any((e.text or "").strip() == "New reel" for e in elements):
                    after = after if after is not None else self.screen.elements()
                    if any((e.text or "").strip() == "New reel" for e in after) and self._find_next(after) is None:
                        log.info("instagram: still on New reel after tile tap; re-tapping tile")
                        self.screen.tap(chosen)
                        self._wait_after_tile_tap(after, timeout_s=3.0)
                return
        self._assert_length(elements, spec)
        if thumbs:
            self.screen.tap(min(thumbs, key=lambda e: (e.bounds[1], e.bounds[0])))
            self._wait_after_tile_tap(elements, timeout_s=2.5)
            return
        if big:
            tile = min(big, key=lambda e: (e.bounds[1], e.bounds[0]))   # top-left is the newest
            self.screen.tap(tile)
        else:
            self.phone.tap(int(width * 0.17), int(height * 0.34))
        self._wait_after_tile_tap(elements, timeout_s=2.5)

    def _assert_length(self, elements: list[Element], spec: PostSpec) -> None:
        """The tile shows the clip's length; a different one means the wrong video."""
        if not spec.length_s:
            return
        for element in elements:
            m = re.fullmatch(r"(\d{1,2}):(\d{2})", element.text.strip())
            if m:
                shown = int(m.group(1)) * 60 + int(m.group(2))
                if abs(shown - spec.length_s) > 2:
                    raise AbortPost(f"the gallery shows a {shown}s video, the clip is {spec.length_s:.0f}s")
                return

    # Instagram throws one-time sheets over the share screen on this build ("Video posts are now shared
    # as reels" with OK; "Others can now download and share your reels" with Continue). Put "Not now"
    # BEFORE "Continue"/"OK" so an "Edits" promo offering both Continue and Not now never launches Play
    # Store in a loop (Bug #23, 2026-12-17).
    _INFO_BUTTONS = ("Not now", "Got it", "OK", "Continue")
    _EDITS_PROMO_DISMISS = ("Not now", "No thanks", "Dismiss", "Close", "Cancel")

    def _is_edits_promo_sheet(self, elements: list[Element]) -> bool:
        """True on an in-app Instagram promo sheet pushing Meta's 'Edits' app (never on caption/home)."""
        if CAPTION.matches(elements) or HOME.matches(elements):
            return False
        own_parts = [
            f"{e.text} {e.desc}".lower()
            for e in elements
            if not (e.resource_id or "").startswith("com.android.systemui:")
            and " notification:" not in (e.desc or "").lower()
            and " notification:" not in (e.text or "").lower()
        ]
        text = " ".join(own_parts)
        return bool(
            re.search(r"\b(?:try edits|get edits|download edits|edits app|open in edits|continue in edits|edits: video editor)\b", text)
            or (re.search(r"\bedits\b", text) and any(k in text for k in ("app", "install", "download", "video editor", "meta")))
        )

    def _dismiss_play_install_sheet(self, elements: list[Element], *, attempt: int) -> None:
        """Dismiss Google Play's 'Edits: Video Editor' sheet: Back -> Close/Close sheet -> force-stop Play."""
        if attempt == 0:
            log.info("instagram: closing Google Play sheet with Back")
            self.screen.press_back()
            time.sleep(0.5)
            return
        if attempt == 1:
            close_btn = (
                find_exact(elements, "Close")
                or find_exact(elements, "Close sheet")
                or next(
                    (
                        e for e in elements
                        if e.enabled
                        and not (e.resource_id or "").startswith("com.android.systemui:")
                        and ((e.desc or "").strip().lower() in ("close", "close sheet")
                             or (e.text or "").strip().lower() in ("close", "close sheet"))
                    ),
                    None,
                )
            )
            if close_btn is not None:
                log.info("instagram: closing Google Play sheet by tapping %r", close_btn.desc or close_btn.text)
                self.screen.tap(close_btn)
                time.sleep(0.5)
                return
            log.info("instagram: closing Google Play sheet with Back (retry)")
            self.screen.press_back()
            time.sleep(0.5)
            return
        log.info("instagram: Play sheet persisted after Back/Close; stopping com.android.vending and resuming Instagram")
        try:
            self.phone.force_stop("com.android.vending", self.user)
        except Exception:  # noqa: BLE001
            pass
        try:
            self.phone.start_app(self.package, self.user)
        except Exception:  # noqa: BLE001
            pass
        time.sleep(0.8)

    def _is_play_install_sheet(self, elements: list[Element]) -> bool:
        """True when Google Play's 'Edits: Video Editor' install promo covers Instagram (2026-12-03)."""
        own_parts = [
            f"{e.text} {e.desc}".lower()
            for e in elements
            if not (e.resource_id or "").startswith("com.android.systemui:")
            and " notification:" not in (e.desc or "").lower()
            and " notification:" not in (e.text or "").lower()
        ]
        text = " ".join(own_parts).replace("google play services", " ")
        promo_markers = ("edits: video editor", "in-app purchases", "about this app")
        if "google play" in text and ("install" in text or any(marker in text for marker in promo_markers)):
            return True
        if "install" in text and any(marker in text for marker in promo_markers):
            return True
        if CAPTION.matches(elements) or self._find_next(elements) is not None:
            return False
        try:
            package, _ = self.phone.fore_app()
            if package == "com.android.vending":
                return True
        except Exception:  # noqa: BLE001
            pass
        return False

    def _screen_past_sheets(
        self,
        timeout_s: float = 45.0,
        initial_elements: list[Element] | None = None,
    ) -> list[Element]:
        """The screen's elements after tapping away any one-time info sheet that covers it."""
        deadline = time.monotonic() + timeout_s
        elements = list(initial_elements) if initial_elements is not None else self.screen.elements()
        play_attempts = 0
        last_info_label: str | None = None
        blocked_info_labels: set[str] = set()
        while time.monotonic() < deadline:
            if self._is_play_install_sheet(elements):
                if last_info_label is not None:
                    log.warning("instagram: info button %r opened Google Play; blocking it on this screen", last_info_label)
                    blocked_info_labels.add(last_info_label)
                    last_info_label = None
                if play_attempts >= 4:
                    log.warning("instagram: Google Play sheet persisted after %d attempts; returning", play_attempts)
                    return elements
                self._dismiss_play_install_sheet(elements, attempt=play_attempts)
                play_attempts += 1
                elements = self.screen.elements()
                continue
            last_info_label = None
            if self._is_edits_promo_sheet(elements):
                dismiss = next(
                    (b for b in (find_exact(elements, t) for t in self._EDITS_PROMO_DISMISS) if b is not None),
                    None,
                )
                if dismiss is not None:
                    log.info("instagram: dismissing Edits promo sheet with %r", dismiss.text or dismiss.desc)
                    self.screen.tap(dismiss)
                else:
                    log.info("instagram: dismissing Edits promo sheet with Back")
                    self.screen.press_back()
                time.sleep(0.35)
                elements = self.screen.elements()
                continue
            if clear_blockers(self.screen, elements, _EDITOR_KEEP, platform="instagram",
                              allow_unknown_dismiss=False) is not None:
                elements = self.screen.elements()
                continue
            button = next(
                (
                    b for t in self._INFO_BUTTONS
                    if t not in blocked_info_labels
                    and (b := find_exact(elements, t)) is not None
                ),
                None,
            )
            if button is None:
                return elements
            label = (button.text or button.desc or "").strip()
            last_info_label = label
            log.info("instagram: tapping one-time sheet button %r", label)
            self.screen.tap(button)
            time.sleep(0.25)
            elements = self.screen.elements()
        return elements

    def _caption_field(self, timeout_s: float = 60.0) -> Element | None:
        """Wait for the caption field, tapping away the one-time sheets that cover it."""
        deadline = time.monotonic() + timeout_s
        initial = self._take_cached_elements()
        delays = (0.12, 0.25, 0.45, 0.8, 1.2)
        step_idx = 0
        while time.monotonic() < deadline:
            elements = self._screen_past_sheets(timeout_s=20.0, initial_elements=initial)
            initial = None
            field = find(elements, "Write a caption") or find(elements, "Add a caption")
            if field is not None:
                return field
            time.sleep(delays[min(step_idx, len(delays) - 1)])
            step_idx += 1
        return None

    def _write_caption(self, spec: PostSpec) -> None:
        """Instagram links pasted hashtags (the plan's note), so the whole caption goes in one paste."""
        field = self._caption_field()
        if field is None:
            raise RuntimeError("the caption field is not on the share screen")
        self.screen.tap(field)
        time.sleep(0.08)
        wanted = "".join(ch for ch in spec.full_caption if ord(ch) < 128)   # see the note below
        if wanted != spec.full_caption:
            log.warning("instagram: non-ASCII characters dropped from the caption (the field mangles them)")
        for attempt in range(3):
            if attempt > 0:
                fresh = self._screen_past_sheets(timeout_s=5.0)
                ref = (
                    find(fresh, "Write a caption")
                    or find(fresh, "Add a caption")
                    or field
                )
                self.screen.tap(ref)
                time.sleep(0.2)
            try:
                self.screen.clear_field()
            except Exception:  # noqa: BLE001 - an empty field may refuse a clear
                pass
            try:
                self.screen.set_text(wanted)
            except Exception as exc:  # noqa: BLE001 - ANR popup or keyboard may steal focus
                err_low = f"{type(exc).__name__} {exc}".lower()
                if attempt < 2 and any(k in err_low for k in ("focus", "uiobjectnotfound", "keyboard")):
                    log.warning("instagram: caption focus lost on attempt %d (%s); re-tapping caption field", attempt + 1, exc)
                    continue
                raise
            time.sleep(0.08)
            flat_wanted = wanted.replace("\n", "").replace("\r", "").lower()
            head, tail = flat_wanted[:20], flat_wanted[-20:]
            actual = (self.screen.focused_text() or "").strip()
            if actual and (head in actual.lower() or tail in actual.lower()):
                self.screen.hide_keyboard()
                return
            page = " ".join(e.text for e in self.screen.elements()).replace("\n", "").lower()
            if head in page or tail in page:
                self.screen.hide_keyboard()
                return
            log.warning("instagram: the caption did not stick (attempt %d): %r", attempt + 1, actual[:60])
        self._shot("instagram-caption")
        raise RuntimeError("the caption could not be written into the share screen")

    def _wait_shared(self, timeout_s: float | None = None, video: Path | None = None) -> None:
        """Wait until Instagram's upload bar and Android upload notification finish (P1 + P4).

        2026-12-07: returning on HOME while 'Posting...' / 'Reel uploading...' was still running
        let `engage` starve the upload and `leave-space` pause it for hours. Wait until upload
        progress clears, scaling timeout to file size and extending while bytes/progress move,
        strictly bounded by `max_upload_wait_s` and `must_finish_by`.
        """
        start = time.monotonic()
        last_vpn = start
        last_beat = start
        last_probe = start - 10.0
        base_s = float(timeout_s) if timeout_s is not None else 300.0
        deadline, hard_deadline = compute_upload_deadlines(
            video,
            started_at=start,
            base_s=base_s,
            max_wait_s=self.max_upload_wait_s,
            must_finish_by=self.must_finish_by,
        )
        tracker = UploadProgressTracker()
        snap: dict[str, object] = {}
        quiet = 0
        last_wake = start - 60.0
        last_ui = start - 60.0
        prev_ui_active: bool | None = None
        delays = (0.25, 0.5, 1.0, 2.0, 3.5, 4.5)
        step_idx = 0
        elements: list[Element] = []
        ui_done = ui_active = on_home = False
        ui_text = ""
        # Risk 2: with `fast_upload_watch` OFF (default) the UI is read on every loop, as on `main`, so a pop-up
        # after Share is handled at once. ON: while the upload notification is active, the UI is read every 10 s.
        notif_first = gates.enabled("fast_upload_watch")
        while True:
            now = time.monotonic()
            notif_tracking = notif_first and bool(snap.get("notif_active"))
            need_ui = (not notif_tracking) or (now - last_ui >= 10.0)
            if need_ui:
                elements = self._safe_elements()
                last_ui = now
                if elements and all((e.resource_id or "").startswith("com.android.systemui:") for e in elements) and (now - last_wake >= 60.0):
                    last_wake = now
                    try:
                        from ..spaces import wake_screen_stealth

                        wake_screen_stealth(self.phone, user_id=self.user)
                    except Exception:  # noqa: BLE001
                        pass
                ui_done = SHARED.matches(elements)
                ui_active = (not ui_done) and self._still_uploading(elements)
                ui_text = self._own_elements_text(elements)
                on_home = HOME.matches(elements)
            state_changed = prev_ui_active is not None and ui_active != prev_ui_active
            prev_ui_active = ui_active
            probe_cadence = delays[min(step_idx, len(delays) - 1)]
            should_probe = (
                notif_tracking or (now - last_probe >= probe_cadence) or ui_done or state_changed
                or (on_home and not ui_active) or (now >= deadline) or (now >= hard_deadline)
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
                ui_done = SHARED.matches(elements)
                ui_active = (not ui_done) and self._still_uploading(elements)
                ui_text = self._own_elements_text(elements)
                on_home = HOME.matches(elements)
            sticky_done = bool(snap.get("sticky_100_done"))
            active = False if sticky_done else bool(ui_active or snap.get("notif_active"))
            done = True if sticky_done else bool((ui_done or snap.get("done")) and not snap.get("notif_active"))
            if done:
                log.info("instagram: share confirmed finished after %ds%s", round(now - start),
                         " (sticky 100%)" if sticky_done else "")
                return
            if snap.get("stalled"):
                waited_s = round(now - start)
                pct_val = snap.get("progress_pct")
                stalled_s = float(snap.get("stalled_s") or 0.0)
                log.warning(
                    "instagram: share stalled at pct=%s for %.0fs without real app TX (waited %ds); stopping wait",
                    pct_val,
                    stalled_s,
                    waited_s,
                )
                self.emit({"t": "warning", "name": "upload stalled", "waited_s": waited_s, **beat_fields(snap)})
                self._shot("instagram-share-stalled")
                raise RuntimeError(f"share stalled at {pct_val}% for {stalled_s:.0f}s with no upload traffic")
            if active:
                quiet = 0
                if state_changed:
                    step_idx = 0
                if need_ui and not self._in_front():
                    try:
                        bring_app_to_front(self.phone, self.package, self.user)
                    except Exception:  # noqa: BLE001
                        pass
            elif on_home:
                quiet += 1
                step_idx = 0
                if quiet >= 2 or (quiet >= 1 and tracker.saw_active):
                    log.info("instagram: share wait quiet on home after %ds", round(now - start))
                    return
            else:
                quiet = 0
                keep = find_exact(elements, "Keep editing")
                if keep is not None:
                    # 2026-12-13 08:58: Back on the Reel editor opened "Save draft? If you go back now, you will
                    # lose this draft." Keep editing is the only safe answer; never Start over, never Save draft.
                    log.warning("instagram: the discard-draft dialog came up while waiting; tapping Keep editing")
                    self.screen.tap(keep)
                    time.sleep(0.4)
                    step_idx = 0
                    continue
                if clear_blockers(self.screen, elements, (), platform="instagram",
                                  allow_unknown_dismiss=False) is not None:
                    time.sleep(0.25)
                    step_idx = 0
                    continue
                if now - start > 12 and not self._on_composer(elements):
                    self.screen.press_back()      # leave the preview/sheet that follows Share
                    time.sleep(0.35)
                    step_idx = 0
            if now - last_beat >= 30.0:
                last_beat = now
                waited_s = round(now - start)
                cap_s = round(max(0.0, hard_deadline - start))
                log.info(
                    "instagram: waiting for share (%ds/%ds, active=%s, pct=%s, tx=+%.1fKB/%.1fKB)",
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
                waited_s = round(now - start)
                log.warning("instagram: share wait hit hard cap after %ds; stopping", waited_s)
                self._shot("instagram-share-unconfirmed")
                raise RuntimeError(f"the share wait hit its hard cap after {waited_s}s")
            if now >= deadline:
                if (active or tracker.saw_active) and (snap.get("moving") or tracker.recently_moving(now)) \
                        and now < hard_deadline:
                    deadline = min(hard_deadline, now + 120.0)
                    waited_s = round(now - start)
                    log.info("instagram: share wait extended at %ds (cap %ds)", waited_s,
                             round(max(0.0, hard_deadline - start)))
                    self.emit({"t": "info", "name": "upload wait extended", "waited_s": waited_s,
                               **beat_fields(snap)})
                else:
                    self._shot("instagram-share-unconfirmed")
                    raise RuntimeError("the share did not finish")
            last_vpn = heal_vpn_interval(self.phone, self.package, self.user, getattr(self, "ensure_vpn", None), last_vpn)
            delay = delays[min(step_idx, len(delays) - 1)]
            step_idx += 1
            time.sleep(min(delay, max(0.05, hard_deadline - now)))

    @staticmethod
    def _on_composer(elements: list[Element]) -> bool:
        """True while the Reel editor / share page is still up (its Share button or caption box is on screen).

        Back from there is not "leave the sheet": it asks to discard the draft. The wait must not press it.
        """
        app = [e for e in elements if not (e.resource_id or "").startswith("com.android.systemui:")]
        if any(e.clickable and e.says("Share") for e in app):
            return True
        return any(find(app, label) is not None for label in ("Write a caption", "Add a caption", "Save draft"))

    @staticmethod
    def _own_elements_text(elements: list[Element]) -> str:
        parts: list[str] = []
        for e in elements:
            combined = f"{e.text} {e.desc}".strip()
            if not combined:
                continue
            low = combined.lower()
            if (e.resource_id.startswith("com.android.systemui:") and "instagram" not in low and "reel" not in low) or (
                " notification:" in low and "instagram notification:" not in low and "reel" not in low
            ):
                continue
            parts.append(low)
        return " ".join(parts)

    @classmethod
    def _still_uploading(cls, elements: list[Element]) -> bool:
        """True while Instagram's own UI or Reel notification still says the Reel is uploading."""
        text = cls._own_elements_text(elements)
        for done_phrase in ("your reel has been shared", "reel shared", "your reel was shared", "upload complete", "posted to reels"):
            text = text.replace(done_phrase, " ")
        return any(
            word in text
            for word in (
                "reel uploading",
                "uploading…",
                "uploading...",
                "uploading",
                "finishing up",
                "posting…",
                "posting...",
                "posting to reels",
                "sharing to reels",
            )
        )

    def _read_new_link(self, pressed_at: float, tries: int = 4, wait_s: float = 30.0) -> tuple[str | None, str | None]:
        """The new reel's link, or (None, why). A link older than the Share press is never returned.

        2026-12-01: the robot read the account's previous reel, because the new one was still
        uploading and the newest tile was the old one. A shortcode holds its upload time, so an old
        link is seen at once; the profile is read again after ``wait_s`` until the new reel shows.
        """
        why = None
        screen = getattr(self, "screen", None)
        last_vpn = time.monotonic()
        ensure_vpn = getattr(self, "ensure_vpn", None)
        phone = getattr(self, "phone", None)
        package = getattr(self, "package", INSTAGRAM)
        user = getattr(self, "user", 0)
        for attempt in range(tries):
            if screen is not None:
                cur_els = (self._take_cached_elements() if attempt == 0 else None) or self._safe_elements()
                if self._still_uploading(cur_els) and attempt + 1 < tries:
                    why = "posted, Reel still uploading on screen"
                    log.info("instagram: Reel still uploading; waiting before reading profile (try %d)", attempt + 1)
                    last_vpn = heal_vpn_interval(phone, package, user, ensure_vpn, last_vpn)
                    time.sleep(wait_s)
                    continue
                self._cached_elements = cur_els
            try:
                url = self._read_link()
            except NeedsHuman:
                raise
            except Exception as exc:  # noqa: BLE001 - the post is out; the link can be asked for
                url, why = None, f"posted, link not readable: {exc}"
                log.warning("instagram: %s", why)
            if url:
                made = shortcode_time(url)
                if made is None or made >= pressed_at - OLD_LINK_SLACK_S:
                    return url, None
                why = f"posted, but the newest reel on the profile is an older one ({url}): not live yet?"
                log.warning("instagram: %s (try %d)", why, attempt + 1)
            if attempt + 1 < tries:
                self._back_to_feed()
                last_vpn = heal_vpn_interval(phone, package, user, ensure_vpn, last_vpn)
                time.sleep(wait_s)
        return None, why

    @staticmethod
    def _is_own_reel_viewer(elements: list[Element]) -> bool:
        """True on Instagram's post-share own-Reel viewer ('Boost reel'/'View insights', no Profile tab)."""
        app_els = [e for e in elements if not (e.resource_id or "").startswith("com.android.systemui:")]
        if PROFILE.matches(app_els) or CAPTION.matches(app_els) or SHARE_SHEET.matches(app_els) or HOME.matches(app_els):
            return False
        words = " ".join(f"{e.text} {e.desc}" for e in app_els).lower()
        return any(m in words for m in ("boost reel", "view insights", "boost post"))

    def _copy_link_from_reel_screen(
        self,
        seen: list[Element],
        tried_openers: set[tuple[str, str, tuple[int, int, int, int]]],
    ) -> tuple[bool, str | None]:
        """Try one untried menu/share opener on a Reel viewer (including Unicode '…'). Returns (opened, url)."""
        app_seen = [e for e in seen if not (e.resource_id or "").startswith("com.android.systemui:")]
        # [NFP] 2026-12-13 bench: the old list tapped the caption's "more" (find_exact "More") and, back on the profile,
        # "Options" -> "Share profile" -> "Copy link", which saved the PROFILE link. Openers are now taken only on a
        # Reel viewer, paper-plane first, and never "More"/"Options"/"Share profile".
        raw_candidates = self._reel_viewer_openers(app_seen)
        candidates: list[Element] = []
        seen_keys: set[tuple[str, str, tuple[int, int, int, int]]] = set()
        for cand in raw_candidates:
            if cand is None:
                continue
            key = (cand.text, cand.desc, cand.bounds)
            if key in seen_keys or key in tried_openers:
                continue
            seen_keys.add(key)
            candidates.append(cand)
        opener = candidates[0] if candidates else None
        if opener is None:
            return False, None
        tried_openers.add((opener.text, opener.desc, opener.bounds))
        self.screen.tap(opener)
        sheet: list[Element] | None = None
        try:
            # [NFP] 2026-12-14 bench: over the VPN the first tap on the paper plane sometimes opens nothing
            # (the viewer is still loading). Wait 5 s, tap the same button once more, then wait 10 s.
            sheet = wait_for(self.screen, SHARE_SHEET, 5, clear=False)
        except Exception:  # noqa: BLE001 - try the next opener / a pop-up below
            pass
        if sheet is None and self._has_reel_opener(self._safe_elements()):
            self.screen.tap(opener)
            try:
                sheet = wait_for(self.screen, SHARE_SHEET, 10, clear=False)
            except Exception:  # noqa: BLE001
                pass
        if sheet is None:
            sheet = self._safe_elements()
        link = find_exact(sheet, "Copy link") or find(sheet, "Copy link") or find(sheet, "Link")
        if link is not None:
            # Risk 3: remember what the clipboard holds BEFORE "Copy link", so an old link is never recorded.
            old_link = self._link_baseline(_instagram_link)
            self.screen.tap(link)
            time.sleep(0.15)
            # [NFP] 2026-12-14 bench: the sheet was still on screen 3 s after "Copy link" and the paste then found an
            # empty clipboard: the tap had not landed. "Copy link" is safe to repeat, so tap it once more.
            still = poll_elements(
                self.screen,
                lambda cur: None if find_exact(cur, "Copy link") is not None else cur,
                timeout_s=2.5,
            )
            if still is None:
                again = find_exact(self._safe_elements(), "Copy link")
                if again is not None:
                    self.screen.tap(again)
                    time.sleep(0.4)
            return True, self._clipboard(old_link)
        self.screen.press_back()
        time.sleep(0.2)
        return True, None

    def _exit_to_nav_with_profile(
        self,
        max_tries: int = 4,
        initial_elements: list[Element] | None = None,
    ) -> list[Element]:
        """Leave a post-share Reel viewer or sub-screen until the bottom Profile tab is visible."""
        height = self.screen.size()[1] if hasattr(self.screen, "size") else 2400
        els = list(initial_elements) if initial_elements is not None else self._safe_elements()
        for _ in range(max_tries):
            app_els = [e for e in els if not (e.resource_id or "").startswith("com.android.systemui:")]
            has_profile = (
                self._on_profile_page(app_els)
                or find(app_els, "Profile") is not None
                or any(e.resource_id.endswith(":id/profile_tab") for e in app_els)
            )
            if has_profile:
                return els
            in_app_back = next(
                (
                    e for e in app_els
                    if e.enabled
                    and e.says("Back")
                    and (e.bounds == (0, 0, 0, 0) or e.bounds[1] < height * 0.30)
                ),
                None,
            )
            if in_app_back is not None:
                self.screen.tap(in_app_back)
                time.sleep(0.2)
                els = self._safe_elements()
                continue
            self._cached_elements = els
            if self._tap_nav("Home"):
                time.sleep(0.2)
                els = self._safe_elements()
                continue
            self.screen.press_back()
            time.sleep(0.2)
            els = self._safe_elements()
        return els

    @classmethod
    def _is_reel_viewer(cls, app_els: list[Element]) -> bool:
        """False on the profile page (its "Options" -> "Share profile" saved a PROFILE link on 2026-12-13)."""
        words = " ".join(f"{e.text} {e.desc}" for e in app_els).lower()
        if "edit profile" in words or "share profile" in words or cls._on_profile_page(app_els):
            return False
        return True

    @classmethod
    def _reel_viewer_openers(cls, app_seen: list[Element]) -> list[Element | None]:
        if not cls._is_reel_viewer(app_seen):
            return []
        def starts(prefix: str) -> Element | None:
            return next((e for e in app_seen if e.enabled and (e.desc or "").lower().startswith(prefix)), None)
        return [
            starts("send post"),
            starts("more actions for this post"),
            starts("more options"),
            find_exact(app_seen, "\u2026"),
            find_exact(app_seen, "..."),
            find_exact(app_seen, "Share"),
        ]

    @classmethod
    def _has_reel_opener(cls, elements: list[Element]) -> bool:
        app_seen = [e for e in elements if not (e.resource_id or "").startswith("com.android.systemui:")]
        return SHARE_SHEET.matches(app_seen) or any(c is not None for c in cls._reel_viewer_openers(app_seen))

    def _read_link(self) -> str | None:
        """Copy link directly if already on the post-share own-Reel viewer, else Profile -> Reels -> newest."""
        cur_els = self._take_cached_elements() or self._safe_elements()
        cur_els = self._leave_wrong_screen(cur_els)
        if self._is_own_reel_viewer(cur_els):
            log.info("instagram: post-share own-Reel viewer detected; copying link directly")
            direct_tried: set[tuple[str, str, tuple[int, int, int, int]]] = set()
            for _ in range(2):
                opened, direct_url = self._copy_link_from_reel_screen(cur_els, direct_tried)
                if direct_url:
                    return direct_url
                if not opened:
                    break
                cur_els = self._safe_elements()
                if not self._is_own_reel_viewer(cur_els):
                    break

        if not self._on_profile_page(cur_els):
            cur_els = self._exit_to_nav_with_profile(initial_elements=cur_els)
            if not self._on_profile_page(cur_els):
                self._cached_elements = cur_els
                if not self._tap_nav("Profile"):
                    self._tap_desc("Profile")
                try:
                    profile_els = wait_for(self.screen, PROFILE, 8)
                except Exception:  # noqa: BLE001
                    # [NFP] 2026-12-14 bench: the Profile tap was ignored (a feed Reel stayed on screen). Tap once more.
                    if not self._tap_nav("Profile"):
                        self._tap_desc("Profile")
                    profile_els = wait_for(self.screen, PROFILE, 20)
            else:
                profile_els = cur_els
        else:
            profile_els = cur_els
        reels = find(profile_els, "Reels")
        width, height = self.screen.size()
        grid: list[Element] = profile_els
        if reels is not None:
            self.screen.tap(reels)
            grid = poll_screen_change(
                self.screen,
                profile_els,
                match_fn=lambda cur: any(
                    re.search(r"\b(reel|video|clip)\b.*\bby\b|\breel\b", e.desc or "", re.I)
                    and e.bounds[1] > height * 0.3 and e.area > 0
                    for e in cur
                ),
                timeout_s=2.0,
                reconnect=self._reconnect_screen,
            ) or self._safe_elements()
        seen: list[Element] = []
        tried_openers: set[tuple[str, str, tuple[int, int, int, int]]] = set()
        for attempt in range(3):
            if attempt > 0 and self._on_profile_page(self._safe_elements()):
                # [NFP] 2026-12-14 bench: the paper-plane tap opened no sheet, the back press left the viewer and the
                # next attempts looked for openers on the profile. Open the Reel again, with fresh openers.
                grid = self._safe_elements()
                tried_openers.clear()
                attempt_tile = True
            else:
                attempt_tile = attempt == 0
            if attempt_tile:
                tiles = [e for e in grid if re.search(r"\b(reel|video|clip)\b.*\bby\b|\breel\b", e.desc or "", re.I)
                         and e.bounds[1] > height * 0.3 and e.area > 0]
                tiles.sort(key=lambda e: (e.bounds[1], e.bounds[0]))
                if not tiles:
                    # [NFP] 2026-12-13 bench: over the VPN the profile grid fills in slowly (436 KB/s): the tile was on
                    # screen a few seconds after the first read, and the blind tap that followed hit a suggestion card.
                    # Wait for the tile (up to 10 s) before any blind tap.
                    waited = poll_elements(
                        self.screen,
                        lambda cur: [e for e in cur if re.search(r"\b(reel|video|clip)\b.*\bby\b|\breel\b", e.desc or "", re.I)
                                     and e.bounds[1] > height * 0.3 and e.area > 0] or None,
                        timeout_s=10.0,
                        reconnect=self._reconnect_screen,
                    )
                    if waited:
                        tiles = sorted(waited, key=lambda e: (e.bounds[1], e.bounds[0]))
                if tiles:
                    self.screen.tap(tiles[0])
                else:
                    now_els = self._leave_wrong_screen(self._safe_elements())
                    if self._on_profile_page(now_els):
                        self.phone.tap(int(width * 0.16), int(height * 0.78))
                    else:
                        log.warning("instagram link: not on the profile grid; no blind tap")
            seen = poll_elements(
                self.screen,
                lambda cur: cur if self._has_reel_opener(cur) else None,
                timeout_s=3.5,
                reconnect=self._reconnect_screen,
                fallback_last=True,
            )
            opened, url = self._copy_link_from_reel_screen(seen, tried_openers)
            if url:
                return url
            if not opened and clear_blockers(self.screen, seen) is None and attempt == 1:
                if self._on_profile_page(self._leave_wrong_screen(self._safe_elements())):
                    self.phone.tap(int(width * 0.16), int(height * 0.45))
        texts = [f"{e.text}|{e.desc}" for e in seen if e.text or e.desc][:40]
        log.warning("instagram link: no menu/share on screen: %s", texts)
        raise RuntimeError("the Reel's menu (...) is not on screen")

    _WRONG_SCREEN_MARKERS = (
        # 2026-12-15: the link read ended on the Edit profile form (Gender picker) after a blind tap, and in Chrome.
        "won't be part of your public profile", "prefer not to say", "change profile photo", "pronouns",
        "customize and control google chrome", "web view", "about:blank",
    )

    @staticmethod
    def _on_edit_or_foreign_screen(elements: list[Element]) -> bool:
        """True on the Edit profile form, its Gender picker, or a Chrome page: never a place to read a Reel link."""
        words = " ".join(f"{e.text} {e.desc}" for e in elements).lower()
        return any(m in words for m in InstagramPoster._WRONG_SCREEN_MARKERS)

    def _leave_wrong_screen(self, elements: list[Element]) -> list[Element]:
        """Back out of the Edit profile form, the Gender picker or a Chrome page (at most 4 steps). Never taps Done."""
        els = elements
        for _ in range(4):
            if not self._on_edit_or_foreign_screen(els):
                return els
            log.warning("instagram link: wrong screen (edit profile / Chrome); leaving it with Cancel or Back")
            cancel = find_exact(els, "Cancel")
            if cancel is not None:
                self.screen.tap(cancel)
            else:
                self.screen.press_back()
            time.sleep(0.4)
            els = self._safe_elements()
        return els

    @staticmethod
    def _on_profile_page(elements: list[Element]) -> bool:
        """True on Profile even when bottom nav carries Home/Search/Create (Dec 6 engage-on-profile bug)."""
        if find(elements, "Your story") is not None or find(elements, "For you") is not None:
            return False
        if InstagramPoster._on_edit_or_foreign_screen(elements):
            return False
        words = " ".join(((e.text or "") + " " + (e.desc or "")) for e in elements).lower()
        return any(m in words for m in ("edit profile", "share profile", "followers", "following"))

    def _back_to_feed(self, initial_elements: list[Element] | None = None) -> list[Element] | None:
        height = self.screen.size()[1] if hasattr(self.screen, "size") else 2400
        tried_tab = False
        next_els: list[Element] | None = list(initial_elements) if initial_elements is not None else None
        on_feed = lambda cur: cur if HOME.matches(cur) and not self._on_profile_page(cur) and not self._is_own_reel_viewer(cur) else None
        for _ in range(5):
            els = next_els if next_els is not None else self.screen.elements()
            next_els = None
            if HOME.matches(els) and not self._on_profile_page(els) and not self._is_own_reel_viewer(els):
                return els
            app_els = [e for e in els if not (e.resource_id or "").startswith("com.android.systemui:")]
            if (self._on_profile_page(els) or self._is_own_reel_viewer(els)) and not tried_tab:
                feed_tab = next(
                    (
                        e for e in app_els
                        if e.enabled
                        and (((e.text or "").strip() in ("Home", "Reels")) or ((e.desc or "").strip() in ("Home", "Reels")))
                        and (e.bounds == (0, 0, 0, 0) or e.bounds[1] > height * 0.80)
                    ),
                    None,
                )
                if feed_tab is not None:
                    tried_tab = True
                    self.screen.tap(feed_tab)
                    next_els = poll_elements(self.screen, on_feed, timeout_s=1.2)
                    continue
            if self._is_own_reel_viewer(els):
                in_app_back = next(
                    (
                        e for e in app_els
                        if e.enabled
                        and e.says("Back")
                        and (e.bounds == (0, 0, 0, 0) or e.bounds[1] < height * 0.30)
                    ),
                    None,
                )
                if in_app_back is not None:
                    self.screen.tap(in_app_back)
                    time.sleep(0.2)
                    continue
            self.screen.press_back()
            next_els = poll_elements(self.screen, on_feed, timeout_s=1.0)
        return next_els

    # -- small helpers -----------------------------------------------------------------------------
    def _tap_desc(self, desc: str, timeout_s: float = 20.0) -> None:
        button = poll_elements(
            self.screen, lambda els: find(els, desc), timeout_s=timeout_s, delays=(0.12, 0.25, 0.45, 0.75, 1.0)
        )
        if button is not None:
            self.screen.tap(button)
            return
        raise RuntimeError(f"'{desc}' is not on screen")

    @staticmethod
    def _find_next(elements: list[Element]) -> Element | None:
        """The screen's Next button: known Instagram Next IDs, exact 'Next', or 'Next →'."""
        for rid_suffix in (":id/clips_right_action_button", ":id/next_button_textview"):
            by_id = next(
                (e for e in elements if e.enabled and (e.resource_id or "").endswith(rid_suffix)),
                None,
            )
            if by_id is not None:
                return by_id
        exact = find_exact(elements, "Next")
        if exact is not None:
            return exact
        for element in elements:
            if not element.enabled:
                continue
            for part in (element.text, element.desc):
                label = (part or "").strip()
                if re.fullmatch(r"next(?:\s*[\u2192\u2794\u279c>])?", label, re.I):
                    return element
        return None

    def _find_share(self, timeout_s: float = 60.0) -> Element:
        """Locate and verify an enabled Share button before claiming the press (self-healing §4 rule 2).

        Measured 2026-11-21 on IG 456: the "New reel" sheet's bottom-right **Next** opens an
        "About Reels" panel whose only button is **Share** (that panel is skipped on later posts).
        """
        deadline = time.monotonic() + timeout_s
        width, height = self.screen.size()
        delays = (0.12, 0.25, 0.45, 0.8, 1.2)
        step_idx = 0
        next_els: list[Element] | None = self._take_cached_elements()
        while time.monotonic() < deadline:
            elements = next_els if next_els is not None else self.screen.elements()
            next_els = None
            if keyboard_visible(self.phone, elements):
                dismissed: list[Element] = []
                dismiss_keyboard_safely(self.screen, self.phone, stay_on_sig=CAPTION, sleep=time.sleep, out_elements=dismissed)
                elements = dismissed or self.screen.elements()
            share = find_exact(elements, "Share")
            if share is not None and share.bounds[1] > height * 0.7:
                self._cached_elements = elements
                return share
            nxt = [
                e for e in elements
                if e.enabled
                and ((e.text or "") + " " + (e.desc or "")).strip().lower().startswith("next")
                and e.bounds[1] > height * 0.85
            ]
            if nxt:
                self.screen.tap(nxt[0])
                next_els = poll_elements(
                    self.screen,
                    lambda cur: cur if (s := find_exact(cur, "Share")) is not None and s.bounds[1] > height * 0.7 else None,
                    timeout_s=3.5,
                )
                step_idx = 0
                continue
            time.sleep(delays[min(step_idx, len(delays) - 1)])
            step_idx += 1
        raise RuntimeError("the 'Share' button is not on screen")

    def _tap_share(self, timeout_s: float = 60.0) -> None:
        self.screen.tap(self._find_share(timeout_s=timeout_s))

    def _tap_exact(self, label: str, timeout_s: float = 20.0) -> None:
        button = poll_elements(
            self.screen, lambda els: find_exact(els, label), timeout_s=timeout_s, delays=(0.12, 0.25, 0.45, 0.75, 1.0)
        )
        if button is not None:
            self.screen.tap(button)
            return
        raise RuntimeError(f"the '{label}' button is not on screen")

    def _clipboard(self, old_link: str | None = None) -> str | None:
        """The copied link. `old_link` is what the clipboard held before "Copy link": it, and a link this job
        already recorded, are never returned (risk 3). The clipboard is polled until a NEW link shows."""
        link, stale_seen = self._poll_fresh_clipboard(_instagram_link, old_link)
        if link:
            return link
        if stale_seen and not self.user:
            # Readable and still the OLD link: pasting it into Chrome or the search box reads the same text.
            return None
        return self._accept_link(self._clipboard_by_paste(), old_link)

    def _clipboard_by_paste(self) -> str | None:
        """Read the space's clipboard by pasting it into Instagram's search box.

        uiautomator2's clipboard is the owner user's (2026-11-30: "Copy link" worked in space 10, but
        the read came back empty). A paste inside the space's own app reads the right clipboard.
        Chrome first: Instagram's own search box lowercases the link, and Reel codes are
        case-sensitive (2026-11-30).
        """
        from ..clip import paste_in_chrome

        link = paste_in_chrome(self.phone, self.screen, self.user, r"https://(?:www\.)?instagram\.com/\S+")
        if link:
            return link
        try:
            for _ in range(5):   # out of the share sheet and the Reel viewer, to the tab bar
                self.screen.press_back()
                time.sleep(0.25)
                els = self.screen.elements()
                if any((setattr(self, "_cached_elements", els) or True) and self._tap_nav(lbl) for lbl in ("Search and explore", "Search", "Explore")):
                    break
            box = poll_elements(self.screen, lambda els: find(els, "Search"), timeout_s=2.0)
            if box is not None:
                self.screen.tap(box)
                time.sleep(0.25)
            self.phone.shell("input keyevent 279")   # KEYCODE_PASTE
            pasted = poll_elements(
                self.screen,
                lambda els: next(
                    (m.group(0) for e in els if (m := re.search(r"https://(?:www\.)?instagram\.com/\S+", f"{e.text} {e.desc}"))),
                    None,
                ),
                timeout_s=1.8,
            )
            if pasted:
                if pasted == pasted.lower():
                    log.warning("instagram link from search is lowercased (wrong): %s", pasted)
                    return None
                return pasted
        except Exception as exc:  # noqa: BLE001 - the caller reports "link not readable"
            texts = [f"{e.text}|{e.desc}" for e in self.screen.elements() if e.text or e.desc][:40]
            log.warning("instagram link by paste failed: %s; screen: %s", exc, texts)
        return None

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
        self.emit({"t": "step", "job": self.job_id, "n": n, "of": 10, "name": name, "ms": spent})
        log.info("instagram step %d/10: %s (%.1fs since the last step)", n, name, spent / 1000.0)

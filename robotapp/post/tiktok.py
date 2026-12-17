"""TikTok: one post, from the phone's own app (PLAN §6.4, §6.6).

The order is fixed by the plan: open the app and clear the known pop-ups, check the handle, `+` → Upload → the
newest video (with a length check) → Next → caption and hashtags → Post. The journal is written *before* the
Post tap; after it, nothing is ever pressed twice — a problem becomes "unsure" and the robot looks for the post.

Screen signatures are the fragile part of any phone robot: TikTok changes them with every version. Each step
waits for a signature instead of sleeping, and a step that does not arrive fails the post *before* the press.
"""

from __future__ import annotations

import logging
import random
import re
import time
from datetime import datetime
from pathlib import Path

from .. import gates
from ..adb import Phone
from ..engage import engage
from ..errors import AbortPost, NeedsHuman
from ..journal import FAILED, POSTED, PRESSED, UNSURE, Journal
from ..play_sheet import PLAY_PACKAGE as _PLAY_PACKAGE
from ..play_sheet import close_play_sheet, dismiss_control, play_in_front, says_play_sheet
from ..recovery import RecoveryContext, Step, StepRunner
from ..ui import Element, Screen, ScreenTimeout, Signature, clear_blockers, find, find_exact, is_system_nav, wait_for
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
    ensure_input_driver_started,
    heal_vpn_interval,
    link_author_ok,
    poll_adaptive,
    poll_elements,
    tap_xy,
)

log = logging.getLogger("robotapp")

TIKTOK_US = "com.zhiliaoapp.musically"
TIKTOK_ID = "com.ss.android.ugc.trill"

_HOME_KEEP = ("For You", "Following", "Inbox", "Profile", "Create")
_CAMERA_KEEP = ("Upload", "Add sound", "Flip", "Record", "Videos", "Photos", "Select", "Next")
_EDITOR_KEEP = ("Next", "Add sound", "Edit", "Sound")
_POST_KEEP = ("Add description", "Who can watch", "Post", "Describe your video", "Everyone can view")

# Play's "TikTok needs to download additional files to add features" sheet: the installed musically is the
# base APK, and Play wants the dynamic modules of its bundle. Measured 2026-11-20/21: it owns the screen
# after Create and again when the camera/editor assets are asked for.
PLAY_PACKAGE = _PLAY_PACKAGE  # one close routine for every flow: robotapp/play_sheet.py


class NotPublished(AbortPost):
    """The Profile is up and holds no video: the press published nothing (not a failed link read)."""


_says_play_sheet = says_play_sheet
_dismiss_control = dismiss_control


def tiktok_package(user: int) -> str:
    """The TikTok build a space uses: G2G's trill in the owner user, the US build everywhere else."""
    return TIKTOK_ID if user == 0 else TIKTOK_US

def _bare(handle: str | None) -> str:
    return (handle or "").strip().lstrip("@").lower()


def _ocr_key(handle: str) -> str:
    """A handle as OCR may read it: look-alike characters folded together."""
    return _bare(handle).translate(str.maketrans("01i|58", "olllsb"))


def _extract_tiktok_url(text: str | None) -> str | None:
    """Return the first TikTok URL in `text`, rejecting URLs left in the clipboard by YouTube/IG (P2/B2)."""
    if not text:
        return None
    m = re.search(r"https?://\S*tiktok\.com/\S+", text, re.I)
    return m.group(0).rstrip(".,;)>\"'") if m else None


def check_handle(seen: str | None, expected: str, strict: bool = True) -> None:
    """Stop before Post when the app is signed in to another account (2026-12-02: G2G posts from the
    owner user, where the user's own accounts also live). No expected handle: nothing to compare.

    A handle that is read and differs always stops. An unreadable one stops only when ``strict``
    (the owner user); a brand's own space holds one account per app, so there it is a warning.
    """
    if not _bare(expected):
        return
    if not _bare(seen):
        if not strict:
            log.warning("tiktok: could not read the signed-in handle (expected @%s); a brand space, going on",
                        _bare(expected))
            return
        raise AbortPost(f"could not read the signed-in handle; expected @{_bare(expected)}: not posting")
    if _bare(seen) != _bare(expected):
        raise AbortPost(f"signed in as @{_bare(seen)}, expected @{_bare(expected)}: not posting")


def _is_gallery(elements: list[Element]) -> bool:
    """True while TikTok's media picker overlay is open (even when Camera stays in the tree behind it)."""
    has_videos = any(e.says("Videos") for e in elements)
    has_photos = any(e.says("Photos") for e in elements)
    has_multi = any("select multiple" in ((e.text or "") + " " + (e.desc or "")).lower() for e in elements)
    return has_multi or (has_videos and has_photos)


def _is_camera(elements: list[Element]) -> bool:
    """True while TikTok's camera capture UI is shown (Camera also has 'Add sound', unlike Editor)."""
    if any(e.says("Flip") for e in elements):
        return True
    has_cam = any(e.says("CAMERA") for e in elements)
    has_dur = any(e.says("15s") or e.says("60s") or e.says("10m") for e in elements)
    return has_cam and has_dur


# The feed, the profile and the inbox say "Sound:", "Edit profile" and so on, so those words alone do not
# prove an editor (2026-12-12 07:36: the For You feed passed as the editor and G2G TikTok never posted).
_NOT_EDITOR = ("For You", "Following", "Inbox", "Shop", "Edit profile", "Share profile", "Add friends")


class _EditorSignature(Signature):
    """Matches TikTok's post-pick editor only — never Camera ('Add sound'), Gallery ('Next') or the feed."""

    def matches(self, elements: list[Element]) -> bool:
        if _is_gallery(elements) or _is_camera(elements):
            return False
        return super().matches(elements)


HOME = Signature("tiktok home", any_of=("For You", "Following", "Inbox", "Profile"))
CAMERA = Signature("tiktok camera", any_of=("Upload", "Add sound", "Flip", "Record"))
GALLERY = Signature("tiktok gallery", any_of=("Videos", "Photos", "Select", "Next"))
EDITOR = _EditorSignature("tiktok editor", any_of=("Next", "Add sound", "Edit", "Sound"), none_of=_NOT_EDITOR)
POST_SCREEN = Signature("tiktok post screen", any_of=("Add description", "Who can watch", "Post", "Describe your video"))
UPLOADED = Signature("tiktok uploaded", any_of=("Video uploaded", "Your video is being uploaded", "Uploading", "Posting"))
PROFILE = Signature(
    "tiktok profile",
    any_of=("Edit profile", "Followers", "Follower", "Profile menu", "Profile views"),
    none_of=("For You",),
)
SHARE_SHEET = Signature("tiktok share sheet", any_of=("Copy link", "Share to", "Save video", "Duet"))
SHARE_ON_TIKTOK = Signature("tiktok share from another app", any_of=("Share on TikTok", "Share to TikTok"))


class TikTokPoster(PosterFlowMixin):
    # How long a tapped profile tile may take to prove it is a video page. A class attribute so a
    # test can shorten it: on the phone the page animates in, on the fake screen it is already there.
    VIDEO_PAGE_WAIT_S = 8.0

    def __init__(
        self,
        phone: Phone,
        screen: Screen,
        journal: Journal,
        job_id: str,
        package: str = TIKTOK_US,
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
        # The recovery context's callbacks (docs/self-healing.md §3); the step engine uses them in Commit 7.
        self.incidents_dir = incidents_dir
        self.ensure_vpn = ensure_vpn
        self.reconnect_screen = reconnect_screen
        self.cool_down = cool_down
        self.handle: str | None = None
        self.sound_added = False
        self._play_dismissals = 0
        self._publish_latch: set[str] = publish_latch if publish_latch is not None else set()
        self._maybe_published = False
        self._baseline_notif: UploadStatus | None = None
        self.must_finish_by = must_finish_by
        self.max_upload_wait_s = max_upload_wait_s
        self.skip_engage = skip_engage
        self.already_open = already_open
        self._active_runner: StepRunner | None = None
        self._cached_elements: list[Element] | None = None
        self._keyboard_dismissed_els: list[Element] | None = None
        self._last_video_els: list[Element] | None = None

    def _is_publish_latched(self) -> bool:
        return self._maybe_published or (self.package in self._publish_latch)

    def _latch_publish(self) -> None:
        self._maybe_published = True
        self._publish_latch.add(self.package)

    def _detect_existing_or_resumed_upload(
        self, elements: list[Element] | None = None
    ) -> tuple[bool, bool, str]:
        """Check notifications and on-screen banners for a resumed or already-triggered TikTok upload.

        2026-12-08: a stuck Dec 7 upload in Space 10 auto-resumed the moment TikTok opened with VPN
        up and went live at 06:03:08 WIB (before step 3 Create); the robot never checked and pressed
        Post again at 06:06:29, publishing a duplicate copy.
        """
        return detect_resumed_upload(
            self.phone,
            self.package,
            self.user,
            self._baseline_notif,
            active_banner=bool(elements and self._still_uploading(elements)),
            done_banner=bool(elements and self._upload_done_banner(elements)),
            platform_label="TikTok",
        )

    def _guard_no_prior_publish(
        self,
        stage: str,
        elements: list[Element] | None = None,
        *,
        video: Path | None = None,
        wait_if_active: bool = True,
    ) -> None:
        """Stop before tapping Create/Post if a publish already happened or is in flight in this sitting."""
        if self._is_publish_latched():
            raise PossiblePublish(
                f"a TikTok publish was already attempted or detected in this sitting ({stage}); refusing to tap Post again"
            )
        is_active, is_done, why = self._detect_existing_or_resumed_upload(elements)
        if not (is_active or is_done):
            return
        self._latch_publish()
        if is_active:
            log.warning("tiktok: %s during %s; waiting for resumed upload and refusing to tap Post", why, stage)
            if wait_if_active:
                try:
                    self._wait_uploaded(video)
                except TypeError:
                    try:
                        self._wait_uploaded()
                    except Exception as exc:  # noqa: BLE001 - still stop as UNSURE, never proceed to Post
                        log.warning("tiktok: resumed upload wait stopped (%s)", exc)
                except Exception as exc:  # noqa: BLE001 - still stop as UNSURE, never proceed to Post
                    log.warning("tiktok: resumed upload wait stopped (%s)", exc)
            raise PossiblePublish(f"{why} during {stage}; refused second publish")
        log.warning("tiktok: %s during %s; refusing to tap Post", why, stage)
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
            phone=self.phone, screen=self.screen, platform="tiktok", package=self.package, user=self.user,
            incidents_dir=self._incidents_dir(), job_id=self.job_id, upload_id=spec.upload_id,
            journal=self.journal,
            # Never a VPN on the owner user (G2G): user 0 has none on purpose.
            ensure_vpn=(self.ensure_vpn if self.user != 0 else None),
            reconnect_screen=self._reconnect_screen, restart_app=self._restart_from_open,
            leave_play=self._leave_play, cool_down=self.cool_down,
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
        result = PostResult(spec.upload_id, spec.platform, FAILED)
        if self._is_publish_latched():
            result.outcome = UNSURE
            result.reason = "a TikTok publish was already attempted or detected in this sitting; refusing to tap Post again"
            log.warning("tiktok: %s", result.reason)
            self.journal.mark(self.job_id, UNSURE, spec.upload_id, spec.platform, {"reason": result.reason})
            return result
        try:
            spec.check_recovery_flag()
        except RecoveryBlocked as exc:
            result.outcome, result.reason = FAILED, str(exc)
            log.warning("tiktok: refused before open (%s)", exc)
            self.journal.mark(self.job_id, FAILED, spec.upload_id, spec.platform, {"reason": result.reason})
            return result
        self._baseline_notif = read_upload_notifications(self.phone, self.package, self.user)
        runner = self._runner(spec)
        try:
            self._step(1, "open app")
            self._run(runner, "open app", self._open, expect_after=HOME, budget=2, keep=_HOME_KEEP)
            # Every guard read is a brand-new screen read (risk 1, 2026-12-12 review): never `runner.last_seen`.
            open_els = self._safe_elements()
            self._guard_no_prior_publish("after open app", elements=open_els, video=spec.video,
                                         wait_if_active=not dry_run)
            self._step(2, "check handle")
            self.handle = self._run(
                runner,
                "check handle",
                lambda: self._check_and_verify_handle(spec),
                expect_before=HOME,
                budget=1,
                keep=_HOME_KEEP,
                restart_from_home=self._open,
                reuse_seen=True,
            )
            result.handle = self.handle
            after_handle_els = self._safe_elements()
            self._guard_no_prior_publish("after check handle", elements=after_handle_els, video=spec.video,
                                         wait_if_active=not dry_run)
            self._step(3, "pick video")
            self._run(
                runner,
                "pick video",
                lambda: self._pick_to_editor(spec),
                expect_before=HOME,
                expect_after=EDITOR,
                budget=2,
                keep=_CAMERA_KEEP,
                restart_from_home=self._open,
            )
            self._step(4, "editor")
            self._run(
                runner,
                "editor",
                lambda: self._editor_to_post(spec),
                expect_before=EDITOR,
                expect_after=POST_SCREEN,
                budget=1,
                keep=_EDITOR_KEEP,
                reuse_seen=True,
            )
            self._step(7, "caption")
            self._run(runner, "caption", lambda: self._write_caption(spec), expect_before=POST_SCREEN, budget=1,
                      keep=_POST_KEEP, reuse_seen=True)
            self._step(8, "settings")
            self._run(runner, "settings", self._ensure_public, expect_before=POST_SCREEN, budget=1,
                      keep=_POST_KEEP, reuse_seen=True)
            # Before the press: the keyboard must be down and Post visible/enabled (self-healing §4 rule 2).
            self._run(runner, "find post", lambda: (self._vpn_gate(), self._find_post())[1],
                      expect_before=POST_SCREEN, budget=1,
                      keep=_POST_KEEP, unknown_dismiss=False, reuse_seen=True)
        except NeedsHuman:
            raise
        except PossiblePublish as exc:
            self._latch_publish()
            result.outcome = UNSURE
            result.reason = str(exc)
            self._shot("tiktok-possible-publish")
            self.journal.mark(self.job_id, UNSURE, spec.upload_id, spec.platform, {"reason": result.reason})
            log.warning("tiktok: %s", result.reason)
            return result
        except Exception as exc:  # noqa: BLE001 - anything here is before the press
            result.reason = str(exc)
            self._shot("tiktok-before-post")
            self.journal.mark(self.job_id, FAILED, spec.upload_id, spec.platform, {"reason": result.reason})
            log.warning("tiktok: failed before Post: %s", exc)
            return result

        if dry_run:
            # Everything up to the press, nothing pressed: what an app update's dry run uses (§12).
            self._shot("tiktok-dry-run")
            result.outcome = "dry_run"
            result.reason = "stopped before Post on purpose"
            log.info("tiktok: dry run reached the post screen; nothing was pressed")
            return result

        # From here on, never press Post twice. The claim happens inside the action, right before the
        # tap: claiming first would make the engine's own post-once guard refuse this very press.
        self._step(9, "press post")
        refused: list[str] = []

        def claim_and_press() -> None:
            # Risk 1: a fresh read right before the guard and the Post tap, never a cached snapshot.
            press_els = self._fresh_elements()
            self._guard_no_prior_publish("before press post", elements=press_els,
                                         video=spec.video, wait_if_active=False)
            spec.check_first_post()
            spec.check_recovery_flag()
            self._pressed_epoch = self._wall_epoch()
            may_press, why_not = self.journal.claim_press(self.job_id, spec.upload_id, spec.platform)
            if not may_press:
                refused.append(why_not)
                raise AbortPost(why_not)
            self._latch_publish()
            self._cached_elements = press_els
            self._tap_exact("Post")

        try:
            self._run(runner, "press post", claim_and_press, phase="press_post",
                      budget=0, unknown_dismiss=False)
        except NeedsHuman:
            raise
        except (FirstPostExpired, RecoveryBlocked) as exc:
            result.outcome, result.reason = FAILED, str(exc)
            return result
        except Exception as exc:  # noqa: BLE001
            result.outcome = UNSURE
            result.reason = refused[0] if refused else f"could not confirm the Post tap: {exc}"
            if refused:
                log.warning("tiktok: %s", result.reason)
            else:
                self.journal.mark(self.job_id, UNSURE, spec.upload_id, spec.platform, {"reason": result.reason})
                self._shot("tiktok-post-tap")
            return result

        def wait_uploaded() -> None:
            try:
                self._wait_uploaded(spec.video)
            except TypeError:
                self._wait_uploaded()

        try:
            self._step(10, "wait for upload")
            # budget=0: _wait_uploaded already runs its own bounded polling loop; retrying a timed-out wait
            # from 0 doubled a 36-min wait on 2026-12-08.
            self._run(runner, "wait for upload", wait_uploaded, phase="post_press", budget=0,
                      unknown_dismiss=False)
            result.outcome = POSTED
        except NeedsHuman:
            raise
        except Exception as exc:  # noqa: BLE001 - the post may well be out; look, don't repeat
            result.outcome = UNSURE
            result.reason = f"post pressed, upload not confirmed: {exc}"
            self.journal.mark(self.job_id, UNSURE, spec.upload_id, spec.platform, {"reason": result.reason})
            self._shot("tiktok-upload")
            return result

        self._step(11, "read link")
        try:
            result.url = self._run(
                runner,
                "read link",
                self._read_link,
                phase="post_press",
                budget=1,
                restart_from_home=self._back_to_feed,
                unknown_dismiss=False,
            )
        except NeedsHuman:
            raise
        except NotPublished as exc:
            # The profile is a better witness than the overlay: nothing was published, so say that
            # instead of "posted, link not readable". The press is still claimed: no second tap.
            result.outcome = UNSURE
            result.reason = f"the press published nothing: {exc}"
            log.warning("tiktok: %s", result.reason)
            self.journal.mark(self.job_id, UNSURE, spec.upload_id, spec.platform, {"reason": result.reason})
            return result
        except Exception as exc:  # noqa: BLE001 - the post is out; the link can be asked for
            result.reason = f"posted, link not readable: {exc}"
            log.warning("tiktok: %s", result.reason)
        result.sound = "trending" if self.sound_added else None
        self.journal.mark(self.job_id, POSTED, spec.upload_id, spec.platform, {"url": result.url})
        if not result.url:
            result.outcome = UNSURE
            result.reason = result.reason or "posted, link not readable"
            self.journal.mark(self.job_id, UNSURE, spec.upload_id, spec.platform, {"reason": result.reason})

        self._step(12, "engage")
        if not self.skip_engage:
            try:
                self._back_to_feed()
                try:
                    result.engaged_s = engage(self.phone, screen=self.screen, platform="tiktok", package=self.package)
                except TypeError:
                    try:
                        result.engaged_s = engage(self.phone, screen=self.screen)
                    except TypeError:
                        result.engaged_s = engage(self.phone)
            except NeedsHuman:
                raise
            except Exception as exc:  # noqa: BLE001 - engagement errors are ignored (§6.4)
                log.warning("tiktok: engagement stopped early: %s", exc)
        else:
            try:
                self._back_to_feed()
            except Exception:  # noqa: BLE001
                pass
        return result

    def _check_and_verify_handle(self, spec: PostSpec) -> str | None:
        handle = self._handle(spec.expect_handle)
        check_handle(handle, spec.expect_handle, strict=self.user == 0)
        return handle

    def _pick_to_editor(self, spec: PostSpec) -> None:
        self._open_editor(spec)
        cached = self._take_cached_elements()
        if cached is not None and EDITOR.matches(cached):
            self._note_seen(cached)
            return
        editor_els = self._wait_past_play(EDITOR, 60)
        if editor_els is not None:
            self._note_seen(editor_els)

    def _editor_to_post(self, spec: PostSpec) -> None:
        self._add_sound_if_asked(spec)
        # The editor animates in; a tap read while it settles lands on nothing (measured
        # 2026-11-21: "Next" was in the tree, the tap did not advance). Wait briefly, then retry Next.
        editor_els = self._take_cached_elements()
        time.sleep(0.1)
        for attempt in range(3):
            if attempt == 0 and editor_els is not None:
                self._cached_elements = editor_els
            self._tap_exact("Next")
            try:
                post_els = wait_for(self.screen, POST_SCREEN, 20, platform="tiktok")
                self._note_seen(post_els)
                return
            except ScreenTimeout:
                after = self.screen.elements()
                self._guard_no_prior_publish("editor next", elements=after, video=spec.video)
                if HOME.matches(after) or UPLOADED.matches(after):
                    self._latch_publish()
                    raise PossiblePublish(
                        "TikTok left the editor to feed/uploading before the post screen; refusing to tap Post"
                    )
                if attempt == 2:
                    raise

    def _find_post(self) -> Element:
        """Locate and verify an enabled Post button with no keyboard over it (self-healing §4 rule 2)."""
        # 2026-12-03 08:57: the ADB Keyboard bar ("Clear Text / Enter / Switch IME") sat over the
        # bottom-right Post button, the tap hit the keyboard and the composer stayed up. Never press
        # while the IME is up: say so before the press instead of guessing after it.
        # Risk 1: a snapshot kept from an earlier keyboard dismissal can be seconds old; read the screen anew.
        self._keyboard_dismissed_els = None
        post_elements = self._dismiss_keyboard()
        if post_elements is None:
            post_elements = self.screen.elements()
            if self._keyboard_visible(post_elements):
                raise AbortPost("keyboard is still covering the Post button")
        self._guard_no_prior_publish("find post", elements=post_elements, wait_if_active=False)
        button = find_exact(post_elements, "Post")
        if button is None or not button.enabled:
            raise RuntimeError("the Post button is not visible on the post screen")
        return button

    @staticmethod
    def _on_profile_page(elements: list[Element]) -> bool:
        """True on Profile even when bottom nav carries Home/Inbox labels (Dec 6 engage-on-profile bug)."""
        if find(elements, "For You") is not None:
            return False
        words = " ".join(((e.text or "") + " " + (e.desc or "")) for e in elements).lower()
        return any(m in words for m in ("edit profile", "share profile", "add bio", "followers"))

    def _back_to_feed(self) -> None:
        """Engagement happens on the For You feed, never on the profile, video page, or a LIVE room."""
        from ..engage import is_live_overlay_text

        height = self.screen.size()[1] if hasattr(self.screen, "size") else 2400
        tried_tab = False
        next_els: list[Element] | None = None
        for _ in range(5):
            els = next_els if next_els is not None else self.screen.elements()
            next_els = None
            app_words = " ".join(
                f"{e.text} {e.desc}"
                for e in els
                if not (e.resource_id or "").startswith("com.android.systemui:")
            )
            live_kind = is_live_overlay_text(app_words)
            if live_kind == "live_room":
                log.info("tiktok: exiting LIVE room before engage")
                self.screen.press_back()
                time.sleep(0.25)
                continue
            if live_kind == "live_preview":
                log.info("tiktok: swiping past LIVE preview before engage")
                if hasattr(self.screen, "swipe_up"):
                    self.screen.swipe_up()
                else:
                    self.screen.press_back()
                time.sleep(0.25)
                continue
            if HOME.matches(els) and not self._on_profile_page(els):
                return
            if self._on_profile_page(els) and not tried_tab:
                home_tab = next(
                    (
                        e for e in els
                        if e.enabled
                        and ((e.text or "").strip() == "Home" or (e.desc or "").strip() == "Home")
                        and (e.bounds == (0, 0, 0, 0) or e.bounds[1] > height * 0.80)
                    ),
                    None,
                )
                if home_tab is not None:
                    tried_tab = True
                    self.screen.tap(home_tab)
                    next_els = poll_elements(
                        self.screen, lambda cur: cur if (HOME.matches(cur) and not self._on_profile_page(cur)) else None, timeout_s=1.2
                    )
                    continue
            self.screen.press_back()
            next_els = poll_elements(
                self.screen, lambda cur: cur if (HOME.matches(cur) and not self._on_profile_page(cur)) else None, timeout_s=1.0
            )

    # -- steps -------------------------------------------------------------------------------------
    def _open(self) -> None:
        from .base import dismiss_system_shade_or_keyguard, wake_if_asleep
        from .permissions import grant_all

        wake_if_asleep(self.phone, user=self.user)

        grant_all(self.phone, self.package, self.user)   # no permission dialogs mid-flow (2026-11-30)
        if self.already_open:
            self.already_open = False
            if self._in_front():
                elements = self._safe_elements()
                if HOME.matches(elements) and not self._handle_play_sheet(elements):
                    self._dismiss_popups(elements)
                    self._note_seen(elements)
                    return
        self.phone.force_stop(self.package, self.user)
        detach_screen(self.screen)
        ensure_input_driver_started(self.screen)
        time.sleep(0.15)
        self.phone.start_app(self.package, self.user)
        stable = 0
        shade_tries = 0
        deadline = time.monotonic() + 90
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
            if self._handle_play_sheet(elements):
                self._back_to_tiktok()
                stable = 0
                step_idx = 0
                continue
            if not self._in_front():
                self._back_to_tiktok()
                stable = 0
                step_idx = 0
                time.sleep(0.25)
                continue
            if HOME.matches(elements):
                stable += 1
                if stable >= 2:
                    self._dismiss_popups(elements)
                    self._note_seen(elements)
                    return
                time.sleep(0.12)
                continue
            else:
                stable = 0
                self._clear_dialog(elements)
            time.sleep(delays[min(step_idx, len(delays) - 1)])
            step_idx += 1
        self._shot("tiktok-open")
        try:
            front = self.phone.fore_app()[0]
        except Exception:  # noqa: BLE001
            front = "?"
        seen = [(e.text or e.desc or "")[:24] for e in self._safe_elements() if (e.text or e.desc)][:8]
        raise ScreenTimeout(f"TikTok did not reach its home screen in 90 s (in front: {front}; screen: {seen})")

    def _back_to_tiktok(self) -> None:
        if self._leave_play():
            return
        self.phone.start_app(self.package, self.user)
        poll_adaptive(self._in_front, timeout_s=3.0)

    def _leave_play(self) -> bool:
        """Press Back once when another app owns the screen; True when TikTok is in front afterwards.

        Safe in the middle of a post (the editor, the caption): it never restarts the app, so a
        dismissed Play sheet returns to the same screen instead of the feed.
        """
        try:
            package, _ = self.phone.fore_app()
        except Exception:  # noqa: BLE001 - a phone that cannot say is not a reason to press Back
            return True
        if not package or package == self.package:
            return True
        self.screen.press_back()
        return bool(poll_adaptive(self._in_front, timeout_s=1.5))

    def _in_front(self) -> bool:
        """Guard against a stale hierarchy: the app actually resumed must be TikTok's."""
        try:
            package, _ = self.phone.fore_app()
        except Exception:  # noqa: BLE001 - if the phone cannot say, trust the screen text
            return True
        if not package:  # a phone (or a fake) that does not answer is not a reason to fail
            return True
        return package == self.package

    def _clear_dialog(self, elements: list[Element]) -> bool:
        """TikTok's own prompts, and Android's. Returns True when something was dismissed."""
        done = clear_blockers(self.screen, elements, _HOME_KEEP, platform="tiktok")
        return done is not None

    def _dismiss_popups(self, elements: list[Element]) -> None:
        clear_blockers(self.screen, elements, _HOME_KEEP, platform="tiktok")

    def _handle(self, expected: str = "", *, strict_ocr: bool = False) -> str | None:
        """The handle on the Profile tab, so a wrong account is caught before anything is posted."""
        found = self._handle_from_tree()
        if found or not _bare(expected):
            return found
        # 2026-12-02: dialogs over the profile ("Continue editing this post?", "Add phone") hide it
        # from the tree, though the handle is drawn. Read the screen by OCR and accept only the
        # expected handle; anything else counts as unreadable (a misread must not name an account).
        try:
            from ..leakcheck import _ocr_trace_text
            text = _ocr_trace_text(self.screen)
        except Exception:  # noqa: BLE001
            return None
        if strict_ocr:
            want_exact = _bare(expected)
            for token in re.findall(r"@\s?([\w.|]+)", text or ""):
                if _bare(token) == want_exact:
                    log.info("tiktok: handle @%s read by strict OCR", token)
                    return "@" + token
            log.info("tiktok: strict OCR saw no exact @%s", want_exact)
            return None
        want = _ocr_key(expected)
        for token in re.findall(r"@\s?([\w.|]+)", text or ""):
            if _ocr_key(token) == want:
                log.info("tiktok: handle @%s read by OCR", _bare(expected))
                return "@" + _bare(expected)
        log.info("tiktok: OCR saw no @%s (tokens: %s)", _bare(expected), re.findall(r"@\s?[\w.|]+", text or "")[:4])
        return None

    @staticmethod
    def _is_android_res_id_handle(raw: str) -> bool:
        return bool(re.fullmatch(r"@\d{5,}", (raw or "").strip()))

    @classmethod
    def _is_profile_tree(cls, elements: list[Element]) -> bool:
        if any(e.resource_id.endswith((":id/video_seek_bar", ":id/long_press_layout", ":id/desc")) for e in elements):
            return False
        if find_exact(elements, "For You") is not None:
            return False
        if any("continue editing" in (e.text or e.desc or "").lower() for e in elements):
            return False
        if EDITOR.matches(elements):
            return False
        for e in elements:
            if e.resource_id.endswith((":id/ta5", ":id/t_3")):
                raw = (e.text or "").strip()
                if raw.startswith("@") and " " not in raw and not cls._is_android_res_id_handle(raw):
                    return True
        if PROFILE.matches(elements):
            return True
        has_exact_edit = any(e.says("Edit") for e in elements)
        has_profile_ctx = any(e.says(lbl) for e in elements for lbl in ("Share profile", "Add bio", "Likes", "Profile"))
        return has_exact_edit and has_profile_ctx

    @classmethod
    def _extract_profile_handle(cls, elements: list[Element]) -> str | None:
        for element in elements:
            if element.resource_id.endswith((":id/ta5", ":id/t_3")):
                raw = (element.text or "").strip()
                if raw.startswith("@") and " " not in raw and not cls._is_android_res_id_handle(raw):
                    return raw
        for element in elements:
            if is_system_nav(element) or (element.resource_id or "").startswith("com.android.systemui:"):
                continue
            if element.resource_id.endswith((":id/desc", ":id/tb5", ":id/r6y")):
                continue
            for text in (element.text, element.desc):
                raw = (text or "").strip()
                if raw.startswith("@") and " " not in raw and not cls._is_android_res_id_handle(raw):
                    return raw
        return None

    def _handle_from_tree(self) -> str | None:
        home_els = self._take_cached_elements()
        _, height = self.screen.size()
        try:
            self._cached_elements = home_els
            self._tap_nav("Profile")
            elements = wait_for(self.screen, PROFILE, 12)
        except ScreenTimeout:
            elements = self.screen.elements()
        if not self._is_profile_tree(elements):
            still_on_bottom_nav = any(
                e.enabled
                and not is_system_nav(e)
                and not (e.resource_id or "").startswith("com.android.systemui:")
                and e.says("Profile")
                and e.bounds[1] >= height * 0.85
                for e in elements
            )
            if still_on_bottom_nav and find_exact(elements, "Save draft") is None:
                try:
                    self._cached_elements = elements
                    self._tap_nav("Profile")
                    elements = wait_for(self.screen, PROFILE, 10)
                except ScreenTimeout:
                    elements = self.screen.elements()
        for attempt in range(3):
            if self._is_profile_tree(elements):
                found = self._extract_profile_handle(elements)
                if found:
                    return found
            # 2026-12-02: a rehearsal that stopped at the Post screen leaves "Continue editing this
            # post?" over the profile; while it is up, the tree shows only the dialog. "Save draft"
            # keeps the old draft and posts nothing ("Edit" would reopen it).
            draft = find_exact(elements, "Save draft")
            if draft is not None:
                log.info("tiktok: closing 'Continue editing this post?' with Save draft")
                self.screen.tap(draft)
                time.sleep(0.35)
                elements = self.screen.elements()
            elif attempt == 0:
                # 03:00: the handle was unreadable and no "Save draft" was in the tree. Back closes
                # a dialog without choosing; then open Profile again and read once more.
                log.info("tiktok: handle not in the tree; pressing Back and reading the profile again")
                self.screen.press_back()
                time.sleep(0.3)
                self._tap_nav("Profile")
                try:
                    elements = wait_for(self.screen, PROFILE, 6)
                    continue
                except ScreenTimeout:
                    elements = self.screen.elements()
                    continue
            else:
                return None
        return None

    def _tap_nav(self, label: str) -> bool:
        """Tap a bottom-bar item by its exact label.

        A substring search is wrong here: the feed's overlay says "Officialicarus profile", and tapping that
        opens the video author's profile instead of your own (which is how step 2 went wrong the first time).
        SystemUI nav buttons (Home, Overview, Back) must also be skipped.
        """
        width, height = self.screen.size()
        cached = self._take_cached_elements()
        cur = cached if cached is not None else self.screen.elements()
        matches = [
            element
            for element in cur
            if not is_system_nav(element)
            and not (element.resource_id or "").startswith("com.android.systemui:")
            and element.enabled
            and element.says(label)
            and element.bounds[1] >= height * 0.85
        ]
        if not matches:
            return False
        target = next((e for e in matches if e.clickable), matches[0])
        self.screen.tap(target)
        return True

    def _open_editor(self, spec: PostSpec) -> None:
        """Get the clip into TikTok's editor.

        The share intent is the reliable route on this build (trill 47.8.3): the camera's upload tile is drawn
        but not exposed to the accessibility tree, so `input tap` on it does nothing. The share sheet shows the
        clip with its own Video button and lands in the same editor. The camera route stays as the fallback for
        a build where the share activity is missing.
        """
        cached_els = self._take_cached_elements()
        if self.package != TIKTOK_US and spec.media_uri and self._share_video(spec):
            if self._share_reached_editor():
                return
            # 2026-12-12 07:35: the share route ended on the For You feed (a Chrome tab had opened over
            # TikTok on the way). Do not wait for an editor that is not coming: use the camera route.
            log.warning("tiktok: the share route did not reach the editor; trying the camera's gallery")
        # The share route can leave its own sheet (or a Play sheet) on screen, and the camera route
        # then looked for the bottom bar inside it and failed (measured 2026-11-20). Back out until
        # the bottom bar's own Create is there; only if that never happens, restart the app once.
        self._step(3, "create")
        for attempt in range(6):
            elements = cached_els if (attempt == 0 and cached_els is not None) else self.screen.elements()
            if self._handle_play_sheet(elements):
                self._leave_play()   # Back only: a restart here would lose the camera we just opened
                continue
            self._cached_elements = elements
            if self._tap_nav("Create"):
                break
            self.screen.press_back()
            time.sleep(0.3)
        else:
            self.phone.force_stop(self.package, self.user)
            time.sleep(0.2)
            self.phone.start_app(self.package, self.user)
            delays = (0.15, 0.3, 0.5, 0.8, 1.2)
            for idx in range(25):
                elements = self.screen.elements()
                if self._handle_play_sheet(elements):
                    self._back_to_tiktok()
                    continue
                self._cached_elements = elements
                if self._tap_nav("Create"):
                    break
                time.sleep(delays[min(idx, len(delays) - 1)])
            else:
                self._tap_desc("Create")
        cam_els = wait_for(self.screen, CAMERA, 30)
        gal_els: list[Element] | None = None
        for attempt in range(3):
            if attempt == 0:
                self._cached_elements = cam_els
            self._open_gallery(force_point=attempt >= 1)
            try:
                gal_els = self._wait_past_play(GALLERY, 8 if attempt == 0 else 15)
                break
            except ScreenTimeout:
                if attempt == 2:
                    raise
                log.info("tiktok: still on camera after gallery tap (attempt %d); retrying", attempt + 1)
        self._cached_elements = gal_els
        self._pick_video(spec)

    def _share_reached_editor(self, timeout_s: float = 30.0) -> bool:
        """After the share sheet's Video tap: True once the editor is up, False when the feed came back.

        The editor needs a few seconds to load, so the feed is only believed after it stayed on screen for
        three reads in a row and the first 8 s have passed. Play's sheet and other pop-ups are cleared
        meanwhile. A False answer is safe: the caller goes on with the camera route, which presses nothing
        that publishes.
        """
        start = time.monotonic()
        deadline = start + timeout_s
        feed_reads = 0
        while time.monotonic() < deadline:
            elements = self.screen.elements()
            if self._handle_play_sheet(elements):
                self._leave_play()
                feed_reads = 0
                continue
            if EDITOR.matches(elements):
                return True
            if clear_blockers(self.screen, elements, ("Next", "Add sound", "Edit", "Sound"), platform="tiktok"):
                feed_reads = 0
                continue
            if self._left_the_app():
                feed_reads = 0
                continue
            if HOME.matches(elements) and not _is_gallery(elements) and not _is_camera(elements):
                feed_reads += 1
                if feed_reads >= 3 and time.monotonic() - start >= 8.0:
                    return False
            else:
                feed_reads = 0
            time.sleep(2.0)
        return EDITOR.matches(self.screen.elements())

    def _wait_past_play(self, signature: Signature, timeout_s: float) -> list[Element]:
        """Wait for `signature`, dismissing Play's 'TikTok needs additional files' sheet whenever it appears.

        The sheet came back mid-flow on 2026-11-20 and covered the editor for the whole 60 s wait;
        the tap that dismisses it is the only way forward (the app is installed from the APK, so Play
        keeps offering the extra modules).
        """
        deadline = time.monotonic() + timeout_s
        delays = (0.1, 0.2, 0.35, 0.55, 0.85, 1.2)
        step_idx = 0
        while time.monotonic() < deadline:
            elements = self._safe_elements()
            if self._handle_play_sheet(elements):
                self._leave_play()      # Back only: never restart TikTok mid-post
                step_idx = 0
                continue
            if signature.matches(elements):
                return elements
            if clear_blockers(self.screen, elements, tuple(signature.any_of) + tuple(signature.all_of),
                              platform="tiktok"):
                step_idx = 0
                continue
            if self._left_the_app():
                step_idx = 0
                continue
            time.sleep(delays[min(step_idx, len(delays) - 1)])
            step_idx += 1
        raise ScreenTimeout(f"waited {timeout_s:.0f}s for '{signature.name}'")

    def _left_the_app(self) -> bool:
        """Recents (Overview) or the launcher came to the front mid-post: go back into TikTok.

        2026-11-30: the phone sat on Recents with TikTok's camera as a card and the gallery wait
        ran out. Back from Recents returns to the last app; if TikTok still is not in front, it
        is brought forward again (start_app resumes it, it does not restart a running app).
        """
        try:
            focus = self.phone.focused_window()
        except Exception:  # noqa: BLE001
            return False
        if not focus or self.package in focus:
            return False
        trace_foreign_front(self.phone, focus[:100], self.package, "(tiktok)")
        # A browser tab on top of TikTok (an ad or a share link opened Chrome, 2026-12-12 07:35) is also "left".
        if re.search(r"Recents|Overview|launcher|NexusLauncher|Launcher|com\.android\.chrome|org\.chromium", focus, re.I):
            log.warning("tiktok: left the app (%s): going back", focus[:100])
            self.screen.press_back()
            if not poll_adaptive(lambda: self.package in (self.phone.focused_window() or ""), timeout_s=1.5):
                self.phone.start_app(self.package, self.user)
                poll_adaptive(lambda: self.package in (self.phone.focused_window() or ""), timeout_s=3.0)
            return True
        return False

    def _handle_play_sheet(self, elements: list[Element]) -> bool:
        """Close Play's "needs additional files" sheet the moment it owns the screen; True when it was there.

        It closes at once: Dismiss/Close if the tree has it, else Back. It never waits for the control to load
        and never taps Download (owner rule 2026-12-14). When it keeps coming back, the app needs what the base
        APK does not have - stop before anything is pressed and say which fix that is, instead of burning the
        whole post on it.
        """
        if not _says_play_sheet(elements):
            if (HOME.matches(elements) or CAMERA.matches(elements) or _is_gallery(elements)
                    or EDITOR.matches(elements) or POST_SCREEN.matches(elements)):
                return False
            if not play_in_front(self.phone):
                return False
        if not close_play_sheet(
            self.phone, self.screen, elements, package=self.package, user=self.user, check_package=True,
        ):
            return False
        self._play_dismissals += 1
        if self._play_dismissals >= 4:
            raise AbortPost(
                "Play's 'additional files' sheet keeps covering TikTok (4 times): the installed app is the "
                "base APK and has no dynamic modules - install the BUNDLE variant of 47.9.1 (same signer "
                "9041803e...cf2ab5ba) in this space, then log in again"
            )
        return True

    def _share_video(self, spec: PostSpec) -> bool:
        """Send the clip to TikTok's share activity; tap its Video button. False when that path is not there."""
        user = self.user
        self.phone.force_stop(self.package, user)
        time.sleep(0.15)
        self.phone.shell(
            f'am start --user {user} -a android.intent.action.SEND -t video/mp4 '
            f"--eu android.intent.extra.STREAM {spec.media_uri} "
            f"-n {self.package}/com.ss.android.ugc.aweme.share.SystemShareActivity",
            timeout=30,
        )
        try:
            # Short wait: on musically 47.9.1 this activity has never appeared (three tries on
            # 2026-11-21), so a long wait is 25 s wasted on every post before the camera route.
            elements = wait_for(self.screen, SHARE_ON_TIKTOK, 6)
        except ScreenTimeout:
            log.warning("tiktok: the share sheet did not appear; trying the camera's gallery")
            return False
        # The sheet slides in; a tap during the slide did nothing on 2026-12-02 08:41 (the sheet stayed
        # and the editor wait ran out). Tap Video again until the sheet is gone (Video is not Post).
        for attempt in range(4):
            button = find_exact(elements, "Video") or find(elements, "Video")
            if button is None:
                return attempt > 0
            if attempt:
                log.info("tiktok: the share sheet is still up; tapping Video again")
                time.sleep(0.25)
            self.screen.tap(button)
            after = poll_elements(self.screen, lambda cur: cur if not SHARE_ON_TIKTOK.matches(cur) else None, timeout_s=2.5)
            if after is not None:
                self._cached_elements = after
                return True
            elements = self.screen.elements()
        return True

    def _open_gallery(self, force_point: bool = False) -> None:
        """The camera's gallery entry: an "Upload" label, else the thumbnail at the bottom left.

        Measured 2026-11-21: this build labels nothing there - the tile is clickable with no text and
        no description, at (0, 2100)-(240, 2280) - so it is found by being a tile in the bottom-left
        corner, and the coordinate tap is the last resort. Measured 2026-12-03 on musically 48.0.4: a
        full-width bottom bar is clickable too, so the tightest corner tile wins and never a bar.
        """
        cached = self._take_cached_elements()
        width, height = self.screen.size()
        point = (int(width * 0.11), int(height * 0.895))
        if force_point:
            tap_xy(self.screen, self.phone, *point)
            return
        cur = cached if cached is not None else self.screen.elements()
        for label in ("Upload", "Gallery", "Uploads"):
            button = find_exact(cur, label) or find(cur, label)
            if button is not None:
                self.screen.tap(button)
                return
        tiles = [
            e for e in cur
            if e.clickable and not is_system_nav(e) and e.bounds[3] < height * 0.95
            and e.bounds[0] < width * 0.25 and e.bounds[2] < width * 0.35
            and e.bounds[1] > height * 0.80
            and (e.bounds[2] - e.bounds[0]) >= width * 0.06 and (e.bounds[3] - e.bounds[1]) >= height * 0.03
        ]
        if tiles:
            self.screen.tap(min(tiles, key=lambda e: e.area))
            return
        tap_xy(self.screen, self.phone, *point)

    def _pick_video(self, spec: PostSpec) -> None:
        cached = self._take_cached_elements()
        elements = cached if cached is not None else self.screen.elements()
        videos_tab = find_exact(elements, "Videos") or find(elements, "Videos")
        if videos_tab is not None:
            self.screen.tap(videos_tab)
            elements = poll_elements(
                self.screen,
                lambda cur: cur if (any(re.fullmatch(r"(\d{1,2}):(\d{2})", (e.text or "").strip()) for e in cur) or not _is_gallery(cur)) else None,
                timeout_s=1.5,
                fallback_last=True,
            )
        width, height = self._window()
        durs = sorted(
            [
                (e, int(m.group(1)) * 60 + int(m.group(2)))
                for e in elements
                if (m := re.fullmatch(r"(\d{1,2}):(\d{2})", (e.text or "").strip()))
            ],
            key=lambda pair: (pair[0].bounds[1], pair[0].bounds[0]),
        )
        tapped = False
        if spec.length_s and durs:
            fits = [(e, sec) for e, sec in durs if abs(sec - spec.length_s) <= 2]
            if not fits:
                if len(durs) == 1:
                    raise AbortPost(f"the gallery shows a {durs[0][1]}s video, the clip is {spec.length_s:.0f}s")
                raise AbortPost(f"the gallery shows {[s for _, s in durs[:6]]}s videos, the clip is {spec.length_s:.0f}s")
            best_dur, _ = fits[0]
            bx, by = best_dur.center
            grid_tiles = [
                e for e in elements
                if e.clickable and not is_system_nav(e)
                and e.bounds[1] >= height * 0.14
                and (width * height) * 0.02 < e.area < (width * height) * 0.45
            ]
            containing = [t for t in grid_tiles if t.bounds[0] <= bx <= t.bounds[2] and t.bounds[1] <= by <= t.bounds[3]]
            if containing:
                self.screen.tap(min(containing, key=lambda t: t.area))
                tapped = True
            elif best_dur is not durs[0][0]:
                tx = max(40, best_dur.bounds[2] - int(width * 0.16))
                ty = max(int(height * 0.20), best_dur.bounds[3] - int(height * 0.08))
                tap_xy(self.screen, self.phone, tx, ty)
                tapped = True
        if not tapped:
            self._assert_length(elements, spec)
            tile = self._first_tile(elements)
            if tile is not None:
                self.screen.tap(tile)
            else:  # the gallery grid is often one big clickable surface: tap the newest tile's corner
                tap_xy(self.screen, self.phone, int(width * 0.17), int(height * 0.34))
        next_after = poll_elements(
            self.screen,
            lambda cur: cur if (
                not _is_gallery(cur)
                or _says_play_sheet(cur)
                or ((n := find_exact(cur, "Next")) is not None and n.enabled and n.clickable)
            ) else None,
            timeout_s=2.0,
        )
        retapped_tile = False
        for attempt in range(4):
            after = next_after if next_after is not None else self.screen.elements()
            next_after = None
            if self._handle_play_sheet(after):
                self._leave_play()
                continue
            if not _is_gallery(after):
                self._cached_elements = after
                break
            nxt = find_exact(after, "Next")
            if nxt is not None and nxt.enabled and nxt.clickable:
                self.screen.tap(nxt)
                next_after = poll_elements(self.screen, lambda cur: cur if not _is_gallery(cur) else None, timeout_s=1.5)
                continue
            if not retapped_tile:
                tile = self._first_tile(after)
                if tile is not None:
                    self.screen.tap(tile)
                else:
                    tap_xy(self.screen, self.phone, int(width * 0.17), int(height * 0.34))
                retapped_tile = True
                next_after = poll_elements(
                    self.screen,
                    lambda cur: cur if (not _is_gallery(cur) or ((n := find_exact(cur, "Next")) is not None and n.enabled and n.clickable)) else None,
                    timeout_s=2.0,
                )
                continue
            if nxt is not None and nxt.enabled:
                self.screen.tap(nxt)
                next_after = poll_elements(self.screen, lambda cur: cur if not _is_gallery(cur) else None, timeout_s=1.5)
            else:
                break

    def _assert_length(self, elements: list[Element], spec: PostSpec) -> None:
        """The tile shows the clip's length; a different one means the wrong video (§6.4 step 5)."""
        if not spec.length_s:
            return
        for element in elements:
            m = re.fullmatch(r"(\d{1,2}):(\d{2})", element.text.strip())
            if m:
                shown = int(m.group(1)) * 60 + int(m.group(2))
                if abs(shown - spec.length_s) > 2:
                    raise AbortPost(f"the gallery shows a {shown}s video, the clip is {spec.length_s:.0f}s")
                return

    def _first_tile(self, elements: list[Element]) -> Element | None:
        clickable = [e for e in elements if e.clickable and e.area > 0]
        if not clickable:
            return None
        width, height = self._window()
        grid = [e for e in clickable if e.bounds[1] >= height * 0.14 and e.area > (width * height) * 0.02]
        if not grid:
            return None
        grid.sort(key=lambda e: (e.bounds[1], e.bounds[0]))
        return grid[0]

    def _add_sound_if_asked(self, spec: PostSpec) -> None:
        """Section 6.6: try a trending sound; if it fails, post without one (unless it is required)."""
        if spec.sound != "trending":
            return
        from .. import sound

        added = sound.add_sound(self.screen, "tiktok")
        self.sound_added = added
        if added:
            log.info("tiktok: a trending sound was added")
            return
        if spec.sound_required:
            raise AbortPost("a trending sound is required but could not be added")
        log.warning("tiktok: no sound could be added; posting without one")

    def _write_caption(self, spec: PostSpec) -> None:
        """One paste of the whole caption, then read it back.

        Typing the hashtags one by one and picking TikTok's suggestions looked realistic but went wrong here:
        the field ended up missing its first line. A single set_text is exact, keeps the line breaks and the
        emoji, and is what a paste does anyway. The field is read back, so a half-written caption cannot post.
        """
        def _find_caption_field(els: list[Element]) -> Element | None:
            return (
                find(els, "Add description")
                or find(els, "Describe your video")
                or find(els, "caption")
                or find(els, "description")
            )

        elements = self._take_cached_elements()
        if elements is None:
            elements = self.screen.elements()
        field = _find_caption_field(elements)
        if field is None:
            raise RuntimeError("the caption field is not on the post screen")
        self.screen.tap(field)
        time.sleep(0.08)
        # 2026-12-03: the trill build mangles emoji ("😭" came out as "ðŸ˜"), so the caption goes in
        # ASCII only - the same rule Instagram's field already needs.
        raw = spec.full_caption
        ascii_only = "".join(ch for ch in raw if ord(ch) < 128)
        wanted = "\n".join(re.sub(r" {2,}", " ", line).rstrip() for line in ascii_only.splitlines()).strip() or ascii_only.strip()
        if wanted != raw:
            log.warning("tiktok: non-ASCII characters dropped from the caption (the field mangles them)")
        flat_wanted = wanted.replace("\n", "").replace("\r", "").lower()
        head, tail = flat_wanted[:20], flat_wanted[-20:]
        for attempt in range(3):
            if attempt > 0:
                fresh = self.screen.elements()
                ref = _find_caption_field(fresh) or field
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
                    log.warning("tiktok: caption focus lost on attempt %d (%s); re-tapping field", attempt + 1, exc)
                    continue
                raise
            time.sleep(0.08)
            actual = (self.screen.focused_text() or "").strip()
            flat_actual = actual.replace("\n", "").replace("\r", "").lower()
            # The box scrolls to the end while the keyboard is up, so only its tail may be readable.
            if actual and (head in flat_actual or tail in flat_actual):
                self._dismiss_keyboard()   # the Post button sits under the IME on this build
                return
            if not actual:
                # Some fields report no text while focused; the screen's own text is the fallback check.
                page = " ".join(e.text for e in self.screen.elements()).replace("\n", "").lower()
                if head in page or tail in page:
                    self._dismiss_keyboard()
                    return
            log.warning("tiktok: the caption did not stick (attempt %d): %r", attempt + 1, actual[:60])
        raise RuntimeError("the caption could not be written into the post screen")

    _KEYBOARD_LABELS = ("clear text", "switch ime", "adb keyboard")

    def _keyboard_visible(self, elements: list[Element]) -> bool:
        """True while an IME is up: its own bar's labels, or the phone's input-method state."""
        if any(e.text.strip().lower() in self._KEYBOARD_LABELS for e in elements):
            return True
        try:
            out = self.phone.shell("dumpsys input_method | grep -m1 mInputShown", timeout=10)
        except Exception:  # noqa: BLE001 - a phone that cannot answer is not proof of a keyboard
            return False
        return "mInputShown=true" in (out or "")

    def _dismiss_keyboard(self) -> list[Element] | None:
        """Close the IME; Back is the fallback when the app ignores the hide request (2026-12-03)."""
        self._keyboard_dismissed_els = None
        self.screen.hide_keyboard()
        time.sleep(0.12)
        for _ in range(2):
            els = self.screen.elements()
            if not self._keyboard_visible(els):
                self._keyboard_dismissed_els = els
                self._note_seen(els)
                return els
            log.info("tiktok: the keyboard is still up; pressing Back")
            self.screen.press_back()
            time.sleep(0.25)
            after = self.screen.elements()
            if not POST_SCREEN.matches(after):
                is_active, is_done, why = self._detect_existing_or_resumed_upload(after)
                in_editor = EDITOR.matches(after)
                if is_active or is_done or HOME.matches(after) or (not in_editor and PROFILE.matches(after)) or UPLOADED.matches(after):
                    self._latch_publish()
                    detail = why or "left post screen for feed/profile after keyboard Back"
                    raise PossiblePublish(f"{detail}; refusing to tap Post again")
                return None
        return None

    def _hashtag_suggestion(self, tag: str) -> Element | None:
        wanted = tag.lstrip("#").lower()
        for element in self.screen.elements():
            text = element.text.strip().lower()
            if text.startswith("#") and wanted in text and element.clickable:
                return element
        return None

    def _ensure_public(self) -> None:
        """§6.4 step 8: everyone can view, no location. A missing control is not an error."""
        cached = self._take_cached_elements()
        elements = cached if cached is not None else self.screen.elements()
        changed = False
        for element in elements:
            if "only you" in element.text.lower() or "only me" in element.text.lower():
                changed = True
                self._keyboard_dismissed_els = None
                self.screen.tap(element)
                again = poll_elements(self.screen, lambda cur: cur if find(cur, "Everyone") is not None else None, timeout_s=1.5, fallback_last=True)
                everyone = find(again, "Everyone")
                if everyone is not None:
                    self.screen.tap(everyone)
                break
        if not changed:
            self._note_seen(elements)

    @staticmethod
    def _own_elements_text(elements: list[Element]) -> str:
        parts: list[str] = []
        for e in elements:
            combined = f"{e.text} {e.desc}".strip()
            if not combined:
                continue
            low = combined.lower()
            if (e.resource_id.startswith("com.android.systemui:") and "tiktok" not in low) or (
                " notification:" in low and "tiktok notification:" not in low
            ):
                continue
            parts.append(low)
        return " ".join(parts)

    @classmethod
    def _upload_done_banner(cls, elements: list[Element]) -> bool:
        txt = cls._own_elements_text(elements)
        return any(w in txt for w in ("upload complete", "video uploaded", "video posted", "your video is live"))

    @classmethod
    def _still_uploading(cls, elements: list[Element]) -> bool:
        """True while TikTok's own UI or TikTok status notification shows an active upload.

        2026-12-05: SystemUI notifications from *other* apps (e.g. 'YouTube notification:
        Uploading 1 video') and finished phrasing ('uploaded') matched the bare substring check
        and froze TikTok's upload wait for 10 minutes after returning to For You.
        """
        txt = cls._own_elements_text(elements)
        for done_phrase in ("upload complete", "uploaded", "your video is live", "video posted"):
            txt = txt.replace(done_phrase, " ")
        return any(word in txt for word in ("uploading", "posting", "processing"))

    def _wait_uploaded(self, video: Path | None = None) -> None:
        """Wait for upload completion (UI bar + Android notification) before engage or app switch.

        Timeout scales to video file size and extends while bytes or percentage advance (P1 + P4),
        strictly bounded by `max_upload_wait_s` (HOLD_MINUTES) and `must_finish_by`.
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
        quiet = 0
        last_wake = pressed_at - 60.0
        last_ui = pressed_at - 60.0
        prev_ui_active: bool | None = None
        delays = (0.25, 0.5, 1.0, 2.0, 3.5, 4.5)
        step_idx = 0
        elements: list[Element] = []
        ui_active = ui_done = home_or_profile = False
        ui_text = ""
        # Risk 2: with `fast_upload_watch` OFF (default) the UI is read on every loop, as on `main`, so a pop-up
        # after Post is handled at once. ON: while the upload notification is active, the UI is read every 10 s.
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
                ui_active = self._still_uploading(elements)
                ui_done = self._upload_done_banner(elements) and not ui_active
                ui_text = self._own_elements_text(elements)
                home_or_profile = HOME.matches(elements) or PROFILE.matches(elements)
            state_changed = prev_ui_active is not None and ui_active != prev_ui_active
            prev_ui_active = ui_active
            probe_cadence = delays[min(step_idx, len(delays) - 1)]
            should_probe = (
                notif_tracking or (now - last_probe >= probe_cadence) or ui_done or state_changed
                or (home_or_profile and not ui_active) or (now >= deadline) or (now >= hard_deadline)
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
                ui_active = self._still_uploading(elements)
                ui_done = self._upload_done_banner(elements) and not ui_active
                ui_text = self._own_elements_text(elements)
                home_or_profile = HOME.matches(elements) or PROFILE.matches(elements)
            sticky_done = bool(snap.get("sticky_100_done"))
            active = False if sticky_done else bool(ui_active or snap.get("notif_active"))
            done = True if sticky_done else bool((ui_done or snap.get("done")) and not active)
            if done:
                if sticky_done:
                    log.info(
                        "tiktok: upload stayed at 100%% for %.0fs without upload traffic; treating upload as done (%ds)",
                        tracker.stuck_100_s,
                        round(now - pressed_at),
                    )
                else:
                    log.info("tiktok: upload confirmed finished after %ds", round(now - pressed_at))
                return
            if snap.get("stalled"):
                waited_s = round(now - pressed_at)
                pct_val = snap.get("progress_pct")
                stalled_s = float(snap.get("stalled_s") or 0.0)
                log.warning(
                    "tiktok: upload stalled at pct=%s for %.0fs without real app TX (waited %ds); stopping wait",
                    pct_val,
                    stalled_s,
                    waited_s,
                )
                self.emit({"t": "warning", "name": "upload stalled", "waited_s": waited_s, **beat_fields(snap)})
                raise RuntimeError(f"upload stalled at {pct_val}% for {stalled_s:.0f}s with no upload traffic")
            if active:
                quiet = 0
                if state_changed:
                    step_idx = 0
                if need_ui and not self._in_front():
                    try:
                        bring_app_to_front(self.phone, self.package, self.user)
                    except Exception:  # noqa: BLE001
                        pass
            elif POST_SCREEN.matches(elements) and find_exact(elements, "Post") is not None:
                if now - pressed_at > 25:
                    raise RuntimeError(
                        "the Post tap did not start an upload (the composer is still up); nothing else was pressed"
                    )
                quiet = 0
            elif home_or_profile:
                quiet += 1
                step_idx = 0
                if quiet >= 3:
                    log.info("tiktok: upload wait quiet on home/profile after %ds", round(now - pressed_at))
                    return
            else:
                quiet = 0
                if clear_blockers(self.screen, elements, ("Post",), platform="tiktok") or self._left_the_app():
                    step_idx = 0
                    continue
            if now - last_beat >= 30.0:
                last_beat = now
                waited_s = round(now - pressed_at)
                cap_s = round(max(0.0, hard_deadline - pressed_at))
                log.info(
                    "tiktok: waiting for upload (%ds/%ds, active=%s, pct=%s, tx=+%.1fKB/%.1fKB%s)",
                    waited_s,
                    cap_s,
                    active,
                    snap.get("progress_pct"),
                    float(snap.get("tx_kb_delta") or 0.0),
                    float(snap.get("tx_kb_total") or 0.0),
                    f", detail={snap.get('detail')!r}" if snap.get("detail") else "",
                )
                self.emit({"t": "info", "name": "waiting for upload", "waited_s": waited_s,
                           **beat_fields(snap)})
            past_wall_deadline = self.must_finish_by is not None and datetime.now(WIB) >= self.must_finish_by
            if now >= hard_deadline or past_wall_deadline:
                waited_s = round(now - pressed_at)
                log.warning("tiktok: upload wait hit hard cap after %ds; stopping", waited_s)
                raise RuntimeError(f"the upload wait hit its hard cap after {waited_s}s")
            if now >= deadline:
                if (active or tracker.saw_active) and (snap.get("moving") or tracker.recently_moving(now)) \
                        and now < hard_deadline:
                    deadline = min(hard_deadline, now + 120.0)
                    waited_s = round(now - pressed_at)
                    log.info(
                        "tiktok: upload wait extended at %ds (cap %ds, pct=%s, tx=+%.1fKB)",
                        waited_s,
                        round(max(0.0, hard_deadline - pressed_at)),
                        snap.get("progress_pct"),
                        float(snap.get("tx_kb_delta") or 0.0),
                    )
                    self.emit({"t": "info", "name": "upload wait extended", "waited_s": waited_s,
                               **beat_fields(snap)})
                else:
                    log.warning("tiktok: upload wait timed out after %ds (not moving)", round(now - pressed_at))
                    raise RuntimeError("the upload overlay did not finish")
            last_vpn = heal_vpn_interval(self.phone, self.package, self.user, getattr(self, "ensure_vpn", None), last_vpn)
            delay = delays[min(step_idx, len(delays) - 1)]
            step_idx += 1
            time.sleep(min(delay, max(0.05, hard_deadline - now)))

    def _read_link(self) -> str | None:
        """The link of the post just made. Public profile first ([NFP] second path), then the phone's own menus."""
        handle = getattr(self, "_link_handle", "") or getattr(self, "_probe_handle", "")
        if handle and not getattr(self, "_skip_web_link", False):
            from .. import weblink

            if getattr(self, "_probe_mode", False):
                pressed = None
            else:
                pressed = getattr(self, "_pressed_epoch", None)
            web = weblink.tiktok_post_link(handle, pressed, wait_s=(0.0 if pressed is None else 90.0))
            if web:
                log.info("tiktok: link read from the public profile of @%s: %s", handle, web)
                return web
            log.info("tiktok: the public profile of @%s gave no new video; reading the link on the phone", handle)
        return self._read_link_on_phone()

    def _read_link_on_phone(self) -> str | None:
        """Profile → newest published video → Share → Copy link, then read the clipboard (§6.4 step 11)."""
        profile_els = self._open_profile()
        self._open_newest_video(profile_els=profile_els)
        sheet_els: list[Element] | None = None
        initial_video_els = self._last_video_els
        self._last_video_els = None
        for attempt in range(2):
            cur = initial_video_els if (attempt == 0 and initial_video_els is not None) else self._safe_elements()
            if SHARE_SHEET.matches(cur):
                sheet_els = cur
                break
            if not self._tap_share(elements=cur):
                self._shot("tiktok-share")
                raise RuntimeError("the video page has no Share button")
            found = poll_elements(
                self.screen, lambda e: e if SHARE_SHEET.matches(e) else None, timeout_s=3.5, reconnect=self._reconnect_screen
            )
            if found and self._leave_play():
                sheet_els = found
                break
            if self._leave_play():
                after = self._safe_elements()
                if SHARE_SHEET.matches(after):
                    sheet_els = after
                    break
        if sheet_els is None:
            sheet_els = wait_for(self.screen, SHARE_SHEET, 20)
        # Risk 3: remember what the clipboard holds BEFORE "Copy link", so an old link is never recorded.
        old_link = self._link_baseline(_extract_tiktok_url)
        for attempt in range(3):
            button = find(sheet_els if attempt == 0 else self._safe_elements(), "Copy link")
            if button is not None:
                self.screen.tap(button)
                break
            time.sleep(0.2)
        else:
            raise RuntimeError("'Copy link' is not in the share sheet")
        time.sleep(0.15)
        link = self._clipboard(old_link)
        # [NFP] prove the copied link is a video of THIS account (a stray feed video has another author)
        proven = link_author_ok(link, getattr(self, "_link_handle", "") or getattr(self, "_probe_handle", ""))
        if link and proven is False:
            log.warning("tiktok: the link read (%s) is a video of another account, not %s; not recording it",
                        link, getattr(self, "_link_handle", "") or getattr(self, "_probe_handle", ""))
            raise RuntimeError("the video that was opened is not this account's own video")
        return link

    def _open_profile(self) -> list[Element]:
        self._cached_elements = self._take_cached_elements()
        if not self._tap_nav("Profile"):
            # 2026-12-12 08:29: the phone sat on TikTok's Search page, which has no bottom bar, and the
            # link read ended on "'Profile' is not on screen". Go back to the feed first, then look again.
            self._back_to_feed()
            if not self._tap_nav("Profile"):
                self._tap_desc("Profile")
        profile_els = wait_for(self.screen, PROFILE, 20)
        if not self._video_tiles(profile_els):
            polled = poll_elements(self.screen, lambda cur: cur if self._video_tiles(cur) else None, timeout_s=1.5)
            if polled is not None:
                return polled
        return profile_els

    def _open_newest_video(self, profile_els: list[Element] | None = None) -> None:
        """Tap the newest *published* video, proving each tap landed on a video page."""
        candidates = self._video_tiles(profile_els)
        for index in range(min(4, len(candidates))):
            tile = candidates[index]
            if index:
                # [NFP] 2026-12-13 bench: after a failed tile the Back landed on the For You feed and the next "tile"
                # tap hit a stranger's video (its link was read as the account's own). Prove the profile again.
                again = self.screen.elements()
                if not PROFILE.matches(again):
                    again = self._open_profile()
                fresh = self._video_tiles(again)
                if index >= len(fresh):
                    break
                tile = fresh[index]
            self.screen.tap(tile)
            if self._wait_video_page(self.VIDEO_PAGE_WAIT_S):
                return
            self.screen.press_back()
            time.sleep(0.35)
        width, height = self.screen.size()
        tap_xy(self.screen, self.phone, int(width * 0.17), int(height * 0.45))  # the grid's first tile, last resort
        if self._wait_video_page(self.VIDEO_PAGE_WAIT_S):
            return
        self.screen.press_back()
        time.sleep(0.3)
        elements = self.screen.elements()
        if PROFILE.matches(elements) and not self._grid_view_counts(elements):
            raise NotPublished("the profile has no published video (the press did not publish this clip)")
        raise RuntimeError("could not open the newest video from the profile")

    def _grid_view_counts(self, elements: list[Element]) -> list[Element]:
        """The view-count labels on the profile grid ("0", "25", "1.2K"): one per published video."""
        width, height = self.screen.size()
        return [
            e for e in elements
            if re.fullmatch(r"\d+(?:\.\d+)?[KkMm]?", (e.text or "").strip())
            and e.bounds[1] >= height * 0.35 and e.bounds[3] <= height * 0.88
            and (e.bounds[2] - e.bounds[0]) >= width * 0.2
        ]

    def _video_tiles(self, elements: list[Element] | None = None) -> list[Element]:
        """Clickable tiles below the profile's header, top-left first — the Drafts row is not one."""
        width, height = self.screen.size()
        cur = elements if elements is not None else self.screen.elements()
        tiles = [
            e for e in cur
            if e.clickable
            and e.bounds[1] >= height * 0.28
            and e.bounds[3] <= height * 0.85
            and (e.bounds[2] - e.bounds[0]) >= width * 0.18
            and (e.bounds[3] - e.bounds[1]) >= height * 0.05
        ]
        tiles.sort(key=lambda e: (e.bounds[1], e.bounds[0]))
        return tiles

    def _wait_video_page(self, timeout_s: float) -> bool:
        """True when the screen is a video page: it has the share arrow a video page has."""
        self._last_video_els = None
        deadline = time.monotonic() + timeout_s
        delays = (0.1, 0.2, 0.35, 0.6, 1.0)
        step_idx = 0
        while time.monotonic() < deadline:
            els = self._safe_elements()
            if self._feed_share(els) is not None:
                self._last_video_els = els
                return True
            if not self._leave_play():   # Play's "additional files" sheet in front: Back out of it
                time.sleep(0.25)
                step_idx = 0
                continue
            time.sleep(delays[min(step_idx, len(delays) - 1)])
            step_idx += 1
        return False

    def _feed_share(self, elements: list[Element] | None = None) -> Element | None:
        """The share arrow on a feed video: its label is "Share video. 1,338 shares"."""
        for element in (elements if elements is not None else self.screen.elements()):
            label = (element.desc or element.text or "").strip().lower()
            if label == "share" or label.startswith("share video"):
                return element
        return None

    def _tap_share(self, elements: list[Element] | None = None) -> bool:
        """The share arrow on a video (see `_feed_share`), waited for: the video page animates in."""
        if elements is not None:
            if SHARE_SHEET.matches(elements):
                return True
            button = self._feed_share(elements)
            if button is not None:
                self.screen.tap(button)
                return True
        deadline = time.monotonic() + 15
        delays = (0.12, 0.25, 0.45, 0.75, 1.0)
        step_idx = 0
        while time.monotonic() < deadline:
            els = self.screen.elements()
            if SHARE_SHEET.matches(els):
                return True
            button = self._feed_share(els)
            if button is not None:
                self.screen.tap(button)
                return True
            time.sleep(delays[min(step_idx, len(delays) - 1)])
            step_idx += 1
        return False

    def _clipboard(self, old_link: str | None = None) -> str | None:
        """The copied link. In a space, uiautomator2 reads the owner user's clipboard, so the link is
        pasted into the space's own Chrome first (as Instagram does), then TikTok's search box.

        `old_link` is what the clipboard held before "Copy link". A link equal to it, or to one this job
        already recorded, is never returned (risk 3): the clipboard is polled until a NEW link shows."""
        from ..clip import paste_in_chrome

        if self.user:
            link = paste_in_chrome(self.phone, self.screen, self.user, r"https://\S*tiktok\.com/\S+")
            if link and self._link_is_fresh(link, old_link):
                self.phone.start_app(self.package, self.user)   # back to TikTok for what follows
                poll_adaptive(self._in_front, timeout_s=1.5)
                return self._remember_link(link)
        link, stale_seen = self._poll_fresh_clipboard(_extract_tiktok_url, old_link)
        if link:
            return link
        if stale_seen and not self.user:
            # The clipboard is readable and still holds the OLD link: pasting it into the search box would
            # only read the same old text. Say "no link" (the post then ends UNSURE, never a wrong link).
            return None
        return self._accept_link(self._paste_into_search(), old_link)

    def _paste_into_search(self) -> str | None:
        """Fallback: paste the space's clipboard into TikTok's search box and read it (§6.4 step 11)."""
        try:
            for _ in range(5):   # out of the share sheet / video page, to the tab bar
                elements = self.screen.elements()
                search = find_exact(elements, "Search") or find(elements, "Search")
                if search is not None:
                    break
                self.screen.press_back()
                time.sleep(0.25)
            else:
                search = None
            if search is None:
                self._tap_desc("Search", 10)
            else:
                self.screen.tap(search)
            time.sleep(0.25)
            self.phone.shell("input keyevent 279")   # KEYCODE_PASTE
            time.sleep(0.2)
            elements = self.screen.elements()
            for e in elements:
                m = re.search(r"https://\S*tiktok\.com/\S+", f"{e.text} {e.desc}")
                if m:
                    return m.group(0)
            text = self.screen.focused_text()
            link = _extract_tiktok_url(text)
            if link:
                return link
            texts = [f"{e.text}|{e.desc}" for e in elements if e.text or e.desc][:40]
            log.warning("tiktok link by paste: no link on screen: %s", texts)
        except Exception as exc:  # noqa: BLE001 - best effort, the post is already out
            log.warning("tiktok link by paste failed: %s", exc)
        return None

    # -- small helpers -----------------------------------------------------------------------------
    def _tap_desc(self, desc: str, timeout_s: float = 20.0) -> None:
        button = poll_elements(
            self.screen, lambda els: find(els, desc), timeout_s=timeout_s, delays=(0.12, 0.25, 0.45, 0.75, 1.0)
        )
        if button is not None:
            self.screen.tap(button)
            return
        raise RuntimeError(f"'{desc}' is not on screen")

    def _tap_exact(self, label: str, timeout_s: float = 20.0) -> None:
        """Wait for a button before tapping it: TikTok's screens animate in, and a single read is too early."""
        cached = self._take_cached_elements()
        if cached is not None:
            button = find_exact(cached, label)
            if button is not None:
                self.screen.tap(button)
                return
        button = poll_elements(
            self.screen, lambda els: find_exact(els, label), timeout_s=timeout_s, delays=(0.12, 0.25, 0.45, 0.75, 1.0)
        )
        if button is not None:
            self.screen.tap(button)
            return
        raise RuntimeError(f"the '{label}' button is not on screen")

    def _window(self) -> tuple[int, int]:
        return self.screen.size()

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
        log.info("tiktok step %d/12: %s (%.1fs since the last step)", n, name, spent / 1000.0)

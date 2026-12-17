"""One step/recovery engine for every poster (self-healing §2-§4).

A poster declares each action as a `Step` (what screen it expects, what to do, what comes next) and
runs it through `StepRunner`. When a screen is not the expected one, `RecoveryEngine` works the same
order every time:

    Guard 0   a state no recovery may touch (heat, battery, CAPTCHA, password, logged out): stop now.
    Guard 0.5 transport and focus: adb back, screen re-attached, screen awake, the right user, the app in front.
    2a        a known pop-up from `popups.json`.
    2b        an unknown dialog: only a safe dismissal or Back, and it is logged for a new rule.
    2c        Back, resume the app, back to the step's home screen, and at most one pre-post restart.
    2d        the environment: adb, screen, user, foreground app, and the space VPN (never on user 0).

The one rule that outranks recovery: once Post/Share/Upload has been claimed, nothing here may run
the action again (`docs/self-healing.md` §4).
"""

from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Generic, Literal, TypeVar

from . import incidents, popups
from .adb import ABORT_TEMP_C, AdbLinkLostError, Battery, batch_shell
from .errors import AbortPost, NonRecoverableStop, StepFailed
from .ui import Element, Signature, _is_fatal_guard_error

log = logging.getLogger("robotapp")

T = TypeVar("T")
Phase = Literal["pre_post", "press_post", "post_press"]

MIN_BATTERY = 30
MAX_TEMP_C = ABORT_TEMP_C

# Windows that may sit on top of a space without the app being "lost": Play, the permission dialogs.
EXPECTED_OVERLAYS = (
    "com.android.vending",
    "com.google.android.permissioncontroller",
    "com.android.permissioncontroller",
    "com.android.systemui",
    "com.hoffnung",
    "android",
)

# A CAPTCHA or a login wall: only a human can clear it (Guard 0, brand scope).
CAPTCHA_WORDS = ("captcha", "verify you are human", "i'm not a robot", "not a robot", "slide to verify",
                 "puzzle", "video selfie", "confirm you're human", "confirm you are human",
                 "confirm your info", "we suspended your account", "help us confirm")
PASSWORD_WORDS = ("enter your password", "forgot password", "show password", "password is incorrect")
CODE_WORDS = ("verification code", "security code", "enter the code", "2-step verification",
              "two-step verification", "two-factor", "2fa", "authenticator")
LOGGED_OUT_WORDS = ("log in to continue", "sign in to continue", "you are logged out", "you've been logged out",
                    "you have been logged out", "session expired", "log in to instagram", "sign in to youtube",
                    "log in to tiktok", "logged out")
# Screens a normal post passes through: a "log in" footer on them is not a logged-out account.
POSTING_WORDS = ("caption", "details", "upload short", "create", "edit", "post now", "share", "select",
                 "cover", "audience", "next", "draft", "profile", "add sound", "post")


# User-generated feed content nodes (TikTok/IG player captions, music tickers, author names).
# Never include generic `:id/title` or `:id/desc` unconditionally: modals across apps use those IDs.
_USER_CONTENT_IDS = (
    ":id/ptm",
    ":id/psc",
    ":id/clips_caption_text",
    ":id/clips_caption_component",
    ":id/clips_caption_text_view",
    ":id/caption_text_view",
    ":id/clips_author_username",
)
_TIKTOK_CAPTION_IDS = (
    "com.zhiliaoapp.musically:id/desc",
    "com.ss.android.ugc.trill:id/desc",
)
# Active short-form player containers whose captions/OCR pixels contain user-generated text.
_ACTIVE_SHORT_VIDEO_IDS = (
    ":id/reel_player_page_container",
    ":id/clips_video_container",
    ":id/clips_viewer_view_pager",
    ":id/view_pager",
    "com.zhiliaoapp.musically:id/long_press_layout",
    "com.zhiliaoapp.musically:id/player_view",
    "com.zhiliaoapp.musically:id/video_seek_bar",
    "com.ss.android.ugc.trill:id/long_press_layout",
    "com.ss.android.ugc.trill:id/player_view",
    "com.ss.android.ugc.trill:id/video_seek_bar",
)
_MODAL_DIALOG_MARKERS = (
    "android:id/alerttitle",
    "android:id/parentpanel",
    "android:id/message",
    "android:id/contentpanel",
    "android:id/buttonpanel",
    ":id/dialog",
    ":id/alert_title",
    ":id/alert_dialog",
    "webview",
    "challenge",
)
_OCR_VIDEO_CAPTCHA_WORDS = tuple(w for w in CAPTCHA_WORDS if w != "puzzle") + (
    "fit the puzzle",
    "slide the puzzle",
    "drag the puzzle",
    "solve the puzzle",
    "complete the puzzle",
    "puzzle piece",
)


def _has_modal_dialog_container(seen: list[Element]) -> bool:
    """True when the tree contains an OS/app modal alert, dialog, webview, or challenge container."""
    return any(
        any(marker in (e.resource_id or "").lower() for marker in _MODAL_DIALOG_MARKERS)
        for e in seen
    )


def _has_active_short_video_player(seen: list[Element]) -> bool:
    """True when accessibility shows an active short-form video player with no modal/alert/challenge container."""
    has_player = any(e.resource_id.endswith(_ACTIVE_SHORT_VIDEO_IDS) for e in seen)
    if not has_player:
        return False
    return not _has_modal_dialog_container(seen)


_CONTENT_OR_BIO_IDS = _USER_CONTENT_IDS + (
    ":id/bio",
    ":id/profile_bio",
    ":id/user_bio",
    ":id/profile_header_bio_text",
    ":id/comment_text",
    ":id/comment_content",
    ":id/video_title",
    ":id/reel_player_title",
)


def _is_player_caption_node(e: Element) -> bool:
    rid = e.resource_id or ""
    return rid == "vision:ocr" or rid.endswith(_USER_CONTENT_IDS) or rid in _TIKTOK_CAPTION_IDS


def _is_caption_or_bio_node(e: Element) -> bool:
    rid = e.resource_id or ""
    return rid == "vision:ocr" or rid.endswith(_CONTENT_OR_BIO_IDS) or rid in _TIKTOK_CAPTION_IDS


def screen_words(seen: list[Element]) -> str:
    return popups.screen_text(seen)


def _has(words: str, needles: tuple[str, ...]) -> bool:
    return any(n in words for n in needles)


def detect_non_recoverable(
    phone: Any,
    seen: list[Element],
    platform: str | None = None,
    *,
    min_battery: int = MIN_BATTERY,
    max_temp_c: float = MAX_TEMP_C,
    battery: Battery | None = None,
    check_screen: bool = True,
    frame: Any = None,
) -> tuple[str, str, str] | None:
    """(scope, kind, why) for a state recovery must not touch, or None. Link-loss, battery and heat first.

    The phone is asked before the screen: heat and a flat battery stop every brand, and asking costs one
    `dumpsys battery`. A transient unreadable phone is not a stop (Guard 0.5 reconnects it), but once
    all transports stay offline past 2 minutes (`link_dead_exceeded()`), stop the sitting cleanly.
    Callers that just took a fresh `battery` reading can pass `battery=...` (and `check_screen=False`
    when only phone-scope guards apply) to avoid a duplicate `dumpsys battery` round-trip.
    """
    if getattr(phone, "link_dead_exceeded", lambda: False)():
        dead_s = float(getattr(phone, "link_dead_seconds", lambda: 120.0)())
        return "phone", "adb_lost", f"no ADB link worked for {int(dead_s)} s across all transports"
    focus_low = ""
    if battery is None:
        batched = (
            batch_shell(
                phone,
                ["dumpsys battery", "dumpsys window | grep -E 'mCurrentFocus|mFocusedWindow'"],
                timeout=15,
            )
            if check_screen
            else None
        )
        if batched is not None:
            out_bat = batched[0]
            m_lvl = re.search(r"level:\s*(\d+)", out_bat)
            m_tmp = re.search(r"temperature:\s*(\d+)", out_bat)
            m_st = re.search(r"status:\s*(\d+)", out_bat)
            if m_lvl and m_tmp:
                battery = Battery(int(m_lvl.group(1)), int(m_tmp.group(1)) / 10.0, m_st.group(1) if m_st else "?")
            focus_lines = [ln.strip() for ln in batched[1].splitlines() if ln.strip()]
            non_null_focus = [ln for ln in focus_lines if not ln.lower().endswith("=null")]
            focus_low = " ".join(non_null_focus or focus_lines).lower()
        else:
            try:
                battery = phone.battery()
            except AdbLinkLostError as exc:
                return "phone", "adb_lost", f"no ADB link worked for {int(exc.dead_s)} s across all transports"
            except Exception as exc:  # noqa: BLE001 - a transient dead adb link is Guard 0.5's job
                if _is_fatal_guard_error(exc):
                    raise
                if getattr(phone, "link_dead_exceeded", lambda: False)():
                    dead_s = float(getattr(phone, "link_dead_seconds", lambda: 120.0)())
                    return "phone", "adb_lost", f"no ADB link worked for {int(dead_s)} s across all transports"
                battery = None
            if check_screen:
                try:
                    focus_low = (getattr(phone, "focused_window", lambda: "")() or "").lower()
                except Exception as exc:  # noqa: BLE001
                    if _is_fatal_guard_error(exc):
                        raise
                    focus_low = ""
    elif check_screen:
        try:
            focus_low = (getattr(phone, "focused_window", lambda: "")() or "").lower()
        except Exception as exc:  # noqa: BLE001
            if _is_fatal_guard_error(exc):
                raise
            focus_low = ""
    if battery is not None:
        if battery.level < min_battery:
            return "phone", "battery", f"battery at {battery.level} % (needs {min_battery} % or more)"
        if battery.temperature_c >= max_temp_c:
            return "phone", "heat", f"phone at {battery.temperature_c:.1f} C (needs under {max_temp_c} C)"
    if not check_screen:
        return None
    if "challengeactivity" in focus_low or "checkpoint" in focus_low:
        return "brand", "captcha", "app challenge/checkpoint screen is in front"
    all_words = screen_words(seen)
    is_posting = _has(all_words, POSTING_WORDS)
    det_hit: tuple[str, str, str] | None = None
    if _has_active_short_video_player(seen):
        # Only bare "puzzle" in active player captions/OCR is exempted (and never when a modal dialog is up).
        # Password, 2FA, logged-out, and all other CAPTCHA phrases remain checked across every node.
        ui_words = screen_words([e for e in seen if not _is_player_caption_node(e)])
        caption_words = screen_words([e for e in seen if _is_player_caption_node(e)])
        if _has(ui_words, CAPTCHA_WORDS) or _has(caption_words, _OCR_VIDEO_CAPTCHA_WORDS):
            det_hit = ("brand", "captcha", "a human check (CAPTCHA / puzzle / selfie) is on screen")
    else:
        if _has(all_words, CAPTCHA_WORDS):
            det_hit = ("brand", "captcha", "a human check (CAPTCHA / puzzle / selfie) is on screen")
    if det_hit is None and _has(all_words, PASSWORD_WORDS):
        det_hit = ("brand", "password", "a password prompt is on screen")
    if det_hit is None and _has(all_words, CODE_WORDS):
        det_hit = ("brand", "2fa", "a verification code is asked for")
    if det_hit is None and _has(all_words, LOGGED_OUT_WORDS) and not is_posting:
        det_hit = ("brand", "logged_out", "the account is logged out")

    # Optional Specialist M2 (default OFF behind ROBOTAPP_ML_SCREEN_GUARD=1, 100% deterministic fallback).
    from . import screen_guard_ml

    if not screen_guard_ml.is_enabled():
        return det_hit

    try:
        guard = screen_guard_ml.get_screen_guard()
        if guard is None or not guard.available:
            return det_hit
        det_caption_only = False
        if det_hit is not None and not _has_modal_dialog_container(seen):
            non_caption_words = screen_words([e for e in seen if not _is_caption_or_bio_node(e)])
            has_non_caption_hazard = (
                _has(non_caption_words, CAPTCHA_WORDS)
                or _has(non_caption_words, PASSWORD_WORDS)
                or _has(non_caption_words, CODE_WORDS)
                or (_has(non_caption_words, LOGGED_OUT_WORDS) and not is_posting)
            )
            det_caption_only = not has_non_caption_hazard
        assessment = guard.assess(
            seen,
            frame=frame,
            bgr=True,
            platform=platform or "",
            focused_window=focus_low,
            deterministic_hit=det_hit,
            deterministic_caption_only=det_caption_only,
            is_posting_screen=is_posting,
        )
        if not assessment.available:
            return det_hit
        if assessment.guard0_hazard_kind is not None:
            return ("brand", assessment.guard0_hazard_kind, assessment.guard0_reason)
        if assessment.caption_false_positive_cleared:
            return None
    except Exception as exc:  # noqa: BLE001 - deterministic fail-open fallback on ML runtime error
        if _is_fatal_guard_error(exc):
            raise
        log.debug("screen_guard_ml fallback to deterministic Guard 0 (%s)", exc)
    return det_hit


@dataclass
class Step(Generic[T]):
    """One action of a post: the screen it starts on, what it does, and the screen it must leave behind."""

    name: str
    action: Callable[[], T]
    phase: Phase = "pre_post"
    expect_before: Signature | None = None
    expect_after: Signature | None = None
    budget: int = 3
    keep_labels: tuple[str, ...] = ()
    allow_unknown_dismiss: bool = True
    restart_from_home: Callable[[], None] | None = None
    settle_before_s: float = 2.0
    settle_after_s: float = 5.0
    poll_s: float = 0.5


@dataclass
class RecoveryContext:
    """Everything recovery may use. Callbacks are the caller's: recovery never invents a phone call."""

    phone: Any
    screen: Any
    platform: str
    package: str
    user: int
    incidents_dir: Path
    job_id: str = ""
    upload_id: str = ""
    brand: str = ""
    journal: Any = None
    ensure_vpn: Callable[[], Any] | None = None
    reconnect_screen: Callable[[], Any] | None = None
    restart_app: Callable[[], Any] | None = None
    leave_play: Callable[[], Any] | None = None
    cool_down: Callable[[], Any] | None = None
    sleep: Callable[[float], None] = time.sleep
    clock: Callable[[], float] = time.monotonic
    min_battery: int = MIN_BATTERY
    max_temp_c: float = MAX_TEMP_C
    popup_counts: dict[str, int] = field(default_factory=dict)
    pre_post_restarts: int = 0
    heat_cools: int = 0

    def pressed(self) -> bool:
        """The journal's answer, per upload. Without a journal there is nothing to press twice."""
        if self.journal is None:
            return False
        return bool(self.journal.pressed(self.job_id, self.upload_id))


class RecoveryEngine:
    """Guard 0 -> Guard 0.5 -> 2a -> 2b -> 2c -> 2d, one pass per call to `recover`."""

    def __init__(self, ctx: RecoveryContext) -> None:
        self.ctx = ctx
        self.attempts: list[dict[str, Any]] = []

    # -- helpers -----------------------------------------------------------------------------------
    def _elements(self) -> list[Element]:
        try:
            return list(self.ctx.screen.elements())
        except Exception as exc:  # noqa: BLE001 - an unreadable screen is what Guard 0.5 is for
            if _is_fatal_guard_error(exc):
                raise
            return []

    def _note(self, stage: str, action: str, recovered: bool, **extra: Any) -> None:
        self.attempts.append({"stage": stage, "action": action, "recovered": recovered, **extra})

    def _save(self, step: Step, result: str, reason: str = "", trigger: str = "", elements: list[Element] | None = None,
              xml: str | None = None) -> Path | None:
        try:
            return incidents.save_incident(
                self.ctx.incidents_dir, platform=self.ctx.platform, step=step.name, phase=step.phase,
                job_id=self.ctx.job_id, upload_id=self.ctx.upload_id, brand=self.ctx.brand, user=self.ctx.user,
                expected_screen=(step.expect_before or step.expect_after).name if (step.expect_before or step.expect_after) else "",
                trigger=trigger, attempts=self.attempts, result=result, reason=reason,
                screen=self.ctx.screen, phone=self.ctx.phone, xml=xml,
            )
        except Exception:  # noqa: BLE001 - a bundle that cannot be written must not hide the real failure
            return None

    def _wake(self) -> None:
        for command in ("input keyevent KEYCODE_WAKEUP", "wm dismiss-keyguard"):
            try:
                self.ctx.phone.shell(command)
            except Exception as exc:  # noqa: BLE001 - best effort
                if _is_fatal_guard_error(exc):
                    raise

    def _guard0(self, seen: list[Element]) -> None:
        last_frame = getattr(self.ctx.screen, "last_frame", None)
        found = detect_non_recoverable(self.ctx.phone, seen, self.ctx.platform,
                                       min_battery=self.ctx.min_battery, max_temp_c=self.ctx.max_temp_c,
                                       frame=last_frame)
        if found is None:
            health_guard = getattr(self.ctx.phone, "health_guard", None) or getattr(self.ctx.screen, "health_guard", None)
            if health_guard is not None and callable(getattr(health_guard, "check_periodic", None)):
                health_guard.check_periodic(allow_heal=not self.ctx.pressed())
            return
        scope, kind, why = found
        step = getattr(self, "step", None)
        # Mid-post heat self-heal: before pressing Post/Share/Upload, allow one screen-off cool-down
        # pass so a transient 46.5 C spike does not abort the whole morning sitting unnecessarily.
        if (
            kind == "heat"
            and self.ctx.cool_down is not None
            and self.ctx.heat_cools < 1
            and not self.ctx.pressed()
            and (step is None or step.phase == "pre_post")
        ):
            self.ctx.heat_cools += 1
            try:
                fresh = self.ctx.cool_down()
                if fresh is not None:
                    self.ctx.screen = fresh
            except Exception as exc:  # noqa: BLE001
                if _is_fatal_guard_error(exc):
                    raise
            self._note("guard0", "heat cool_down", True)
            recheck = detect_non_recoverable(self.ctx.phone, seen, self.ctx.platform,
                                             min_battery=self.ctx.min_battery, max_temp_c=self.ctx.max_temp_c)
            if recheck is None:
                return
            scope, kind, why = recheck
        self._note("guard0", kind, False)
        bundle = self._save(step, "needs_human", why, trigger=kind, elements=seen) if step is not None else None
        raise NonRecoverableStop(why, scope=scope, kind=kind, incident_dir=str(bundle) if bundle else None)

    # -- the stages --------------------------------------------------------------------------------
    def guard_transport(self) -> list[Element]:
        """Guard 0.5: adb, the screen, the wake state, the right user, the app in front."""
        phone, ctx = self.ctx.phone, self.ctx
        try:
            online = phone.online()
        except Exception as exc:  # noqa: BLE001
            if _is_fatal_guard_error(exc):
                raise
            online = False
        if not online:
            relink = getattr(phone, "_relink_rounds", None) or getattr(phone, "_relink", None)
            recovered_link = False
            if callable(relink):
                try:
                    recovered_link = bool(relink())
                except Exception as exc:  # noqa: BLE001
                    if _is_fatal_guard_error(exc):
                        raise
                    recovered_link = False
            if not recovered_link and getattr(phone, "link_dead_exceeded", lambda: False)():
                dead_s = float(getattr(phone, "link_dead_seconds", lambda: 120.0)())
                why = f"no ADB link worked for {int(dead_s)} s across all transports"
                self._note("0.5", "adb_lost", False)
                raise NonRecoverableStop(why, scope="phone", kind="adb_lost")
            try:
                phone.close_system_dialogs()
            except Exception as exc:  # noqa: BLE001
                if _is_fatal_guard_error(exc):
                    raise
            self._note("0.5", "adb reconnect", recovered_link)
        if ctx.reconnect_screen is not None:
            try:
                fresh = ctx.reconnect_screen()
                if fresh is not None:
                    ctx.screen = fresh
            except Exception as exc:  # noqa: BLE001
                if _is_fatal_guard_error(exc):
                    raise
        self._wake()
        try:
            user = phone.current_user()
        except Exception as exc:  # noqa: BLE001
            if _is_fatal_guard_error(exc):
                raise
            user = ctx.user
        if user != ctx.user:
            try:
                phone.switch_user(ctx.user)
                self._note("0.5", f"switch to user {ctx.user}", True)
            except Exception as exc:  # noqa: BLE001
                if _is_fatal_guard_error(exc):
                    raise
        try:
            package, _ = phone.fore_app()
        except Exception as exc:  # noqa: BLE001
            if _is_fatal_guard_error(exc):
                raise
            package = ""
        if package and package != ctx.package and package not in EXPECTED_OVERLAYS:
            try:
                phone.start_app(ctx.package, ctx.user)
                self._note("0.5", f"bring {ctx.package} forward", True)
            except Exception as exc:  # noqa: BLE001
                if _is_fatal_guard_error(exc):
                    raise
        return self._elements()

    def stage_2a(self, step: Step, seen: list[Element]) -> bool:
        match = popups.match_known(seen, platform=self.ctx.platform, keep_labels=step.keep_labels,
                                   counts=self.ctx.popup_counts)
        if match is None:
            return False
        if match.limit_reached:
            self._note("2a", f"{match.rule.id}: limit reached", False, rule=match.rule.id)
            return False
        done = popups.execute_known(self.ctx.screen, match, counts=self.ctx.popup_counts, sleep=self.ctx.sleep, seen=seen)
        self._note("2a", f"{match.rule.id}: {match.action}", done is not None, rule=match.rule.id)
        if match.after == "leave_play":
            if self.ctx.leave_play is not None:
                self.ctx.leave_play()
            else:
                try:
                    self.ctx.phone.force_stop("com.android.vending", self.ctx.user)
                    self.ctx.phone.start_app(self.ctx.package, self.ctx.user)
                except Exception as exc:  # noqa: BLE001
                    if _is_fatal_guard_error(exc):
                        raise
        elif match.after == "resume_app":
            try:
                self.ctx.phone.start_app(self.ctx.package, self.ctx.user)
            except Exception as exc:  # noqa: BLE001
                if _is_fatal_guard_error(exc):
                    raise
        return done is not None

    def stage_2b(self, step: Step, seen: list[Element]) -> bool:
        if not step.allow_unknown_dismiss:
            return False
        from . import screen_guard_ml

        if screen_guard_ml.is_enabled():
            try:
                guard = screen_guard_ml.get_screen_guard()
                if guard is not None and guard.available:
                    ass = guard.assess(
                        seen,
                        frame=getattr(self.ctx.screen, "last_frame", None),
                        bgr=True,
                        platform=self.ctx.platform,
                    )
                    if ass.available and screen_guard_ml.safe_popup_recommendation(ass) == "stop_needs_human":
                        self._note("2b", "ml_guard0_refuse_dismiss", False, reason=ass.guard0_reason or ass.popup_action)
                        return False
            except Exception as exc:  # noqa: BLE001
                if _is_fatal_guard_error(exc):
                    raise
        decision = popups.classify_unknown(seen, keep_labels=step.keep_labels)
        if decision is None:
            return False
        before = screen_words(seen)
        popups.execute_unknown(self.ctx.screen, decision, sleep=self.ctx.sleep)
        after = screen_words(self._elements())
        worked = after != before
        bundle = self._save(step, "recovered", "unknown dialog", trigger="unknown_popup", elements=seen)
        try:
            incidents.log_unknown_popup(self.ctx.incidents_dir, platform=self.ctx.platform, step=step.name,
                                        incident_dir=bundle or "", elements=seen,
                                        action=f"{decision.action}:{decision.label}", worked=worked)
        except Exception:  # noqa: BLE001
            pass
        self._note("2b", f"{decision.action}: {decision.label}", worked, reason=decision.reason)
        return True

    def _app_in_front(self) -> bool:
        try:
            package, _ = self.ctx.phone.fore_app()
        except Exception as exc:  # noqa: BLE001 - if the phone cannot say, rely on the screen signature
            if _is_fatal_guard_error(exc):
                raise
            return True
        if not package:
            return True
        return package == self.ctx.package

    def stage_2c(self, step: Step, seen: list[Element], target: Signature | None = None) -> bool:
        """Back, resume the app, the step's home screen, and at most one pre-post restart.

        True only when the target screen is really back: a `start_app` that did not raise is not a
        recovery. A restart is never allowed once Post is claimed (it would walk the same upload back
        to its Post button); Back and resuming the app still are, for the post-press reads.
        """
        check_target = target if target is not None else (step.expect_before or step.expect_after)
        for _ in range(2):
            try:
                self.ctx.screen.press_back()
            except Exception as exc:  # noqa: BLE001
                if _is_fatal_guard_error(exc):
                    raise
                break
            self.ctx.sleep(1.2)
            if (check_target is None or self._matches(check_target, self._elements())) and self._app_in_front():
                self._note("2c", "back", True)
                return True
        try:
            self.ctx.phone.start_app(self.ctx.package, self.ctx.user)
        except Exception as exc:  # noqa: BLE001
            if _is_fatal_guard_error(exc):
                raise
        if (check_target is None or self._matches(check_target, self._elements())) and self._app_in_front():
            self._note("2c", "resume app", True)
            return True
        if step.restart_from_home is not None:
            try:
                step.restart_from_home()
            except Exception as exc:  # noqa: BLE001
                if _is_fatal_guard_error(exc):
                    raise
            matched = (check_target is None or self._matches(check_target, self._elements())) and self._app_in_front()
            self._note("2c", "restart from home", matched)
            if matched:
                return True
        if step.phase == "pre_post" and not self.ctx.pressed() and self.ctx.pre_post_restarts < 1 \
                and self.ctx.restart_app is not None:
            self.ctx.pre_post_restarts += 1
            try:
                self.ctx.restart_app()
            except Exception as exc:  # noqa: BLE001
                if _is_fatal_guard_error(exc):
                    raise
            self._note("2c", "one pre-post restart", True)
            return True
        return False

    def stage_2d(self) -> bool:
        """The environment: adb, wake, user, foreground app, and the space VPN - never on user 0."""
        repaired = False
        self._wake()
        try:
            if not self.ctx.phone.online():
                relink = getattr(self.ctx.phone, "_relink_rounds", None) or getattr(self.ctx.phone, "_relink", None)
                if callable(relink):
                    repaired = bool(relink()) or repaired
        except Exception as exc:  # noqa: BLE001
            if _is_fatal_guard_error(exc):
                raise
        if self.ctx.user != 0 and self.ctx.ensure_vpn is not None:
            try:
                vpn_res = self.ctx.ensure_vpn()
                if vpn_res is not False:
                    repaired = True
                    if self.ctx.package:
                        try:
                            raw_fore = self.ctx.phone.fore_app()
                            fore_pkg = raw_fore[0] if isinstance(raw_fore, tuple) else str(raw_fore or "")
                            if fore_pkg != self.ctx.package:
                                self.ctx.phone.start_app(self.ctx.package, self.ctx.user)
                        except Exception as exc:  # noqa: BLE001
                            if _is_fatal_guard_error(exc):
                                raise
            except Exception as exc:  # noqa: BLE001
                if _is_fatal_guard_error(exc):
                    raise
        self._note("2d", "environment", repaired)
        return repaired

    # -- the loop ----------------------------------------------------------------------------------
    def _matches(self, signature: Signature | None, seen: list[Element]) -> bool:
        return signature is None or signature.matches(seen)

    def recover(self, step: Step, seen: list[Element] | None, exc: BaseException | None = None) -> list[Element]:
        """One recovery pass. Raises NonRecoverableStop; otherwise returns the screen as it is now."""
        self.step = step
        elements = list(seen) if seen is not None else self._elements()
        self._guard0(elements)
        elements = self.guard_transport()
        self._guard0(elements)
        if self.stage_2a(step, elements):
            return self._elements()
        if self.stage_2b(step, elements):
            return self._elements()
        if self.stage_2c(step, elements, step.expect_before):
            return self._elements()
        self.stage_2d()
        return self._elements()


class StepRunner(Generic[T]):
    """Runs one `Step` with recovery, and never runs its action twice once Post is claimed."""

    def __init__(self, ctx: RecoveryContext) -> None:
        self.ctx = ctx
        self.last_seen: list[Element] | None = None
        self.before_seen: list[Element] | None = None
        self._action_seen: list[Element] | None = None

    def note_seen(self, elements: list[Element] | None) -> None:
        """Record a fresh screen read performed inside a step action so `_settle` reuses it."""
        self._action_seen = list(elements) if elements is not None else None

    def take_before_seen(self) -> list[Element] | None:
        """Consume the verified `expect_before` snapshot once at the start of a step action."""
        seen = self.before_seen
        self.before_seen = None
        return seen

    def _safe_elements(self, engine: RecoveryEngine) -> list[Element]:
        """Read screen elements, triggering Guard 0.5 transport/screen reconnect on transient u2 drops."""
        try:
            return list(self.ctx.screen.elements())
        except Exception as exc:  # noqa: BLE001 - transient uiautomator2 drop is Guard 0.5's job
            if _is_fatal_guard_error(exc):
                raise
            return engine.guard_transport()

    def _settle(
        self,
        engine: RecoveryEngine,
        step: Step,
        signature: Signature | None,
        timeout_s: float,
        *,
        initial: list[Element] | None = None,
    ) -> list[Element] | None:
        if signature is None:
            return initial if initial is not None else []
        if initial is not None and signature.matches(initial):
            return initial
        deadline = self.ctx.clock() + timeout_s
        while True:
            seen = self._safe_elements(engine)
            if signature.matches(seen):
                return seen
            if self.ctx.clock() >= deadline:
                return None
            self.ctx.sleep(step.poll_s)

    def _recover(self, engine: RecoveryEngine, step: Step, seen: list[Element] | None) -> list[Element]:
        """One recovery pass that also settles: a pop-up closed is not a screen reached yet."""
        elements = engine.recover(step, seen)
        return self._settle(engine, step, step.expect_before, step.settle_before_s, initial=elements) or elements

    def _guard(self, engine: RecoveryEngine, step: Step, seen: list[Element] | None = None) -> list[Element]:
        """Guard 0 before every attempt, not only inside recovery: heat or a human wall stops the step."""
        els = list(seen) if seen is not None else self._safe_elements(engine)
        engine._guard0(els)
        return els

    def _log_step_error(self, step: Step, exc: BaseException) -> None:
        """[NFP] The first error of a step, with what the screen showed. The incident bundle only keeps the LAST state,
        after the recovery has already moved the app (2026-12-13: a lost Instagram editor left no trace of its cause)."""
        try:
            texts = [f"{e.text or e.desc}" for e in (self.ctx.screen.elements() or []) if (e.text or e.desc)][:30]
        except Exception:  # noqa: BLE001 - diagnostics must never change the outcome
            texts = []
        log.warning("step '%s' (%s) raised %s: %s | screen: %s", step.name, step.phase, type(exc).__name__,
                    str(exc)[:160], texts)

    def run(self, step: Step[T], *, reuse_seen: bool = False) -> T:
        engine = RecoveryEngine(self.ctx)
        engine.step = step
        prev_seen = (
            self.last_seen
            if (
                reuse_seen
                and self.last_seen is not None
                and step.expect_before is not None
                and step.expect_before.matches(self.last_seen)
            )
            else None
        )
        self.last_seen = None
        initial_seen = self._guard(engine, step, seen=prev_seen)
        seen = self._settle(engine, step, step.expect_before, step.settle_before_s, initial=initial_seen)
        budget = step.budget
        recovered_before = False
        while not engine._matches(step.expect_before, seen or []):
            if budget <= 0:
                bundle = engine._save(step, "failed_before_post", f"never reached '{step.expect_before.name}'",
                                      trigger="expect_before")
                raise StepFailed(step.name, step.phase, f"never reached '{step.expect_before.name}'",
                                 incident_dir=str(bundle) if bundle else None, attempts=engine.attempts)
            budget -= 1
            recovered_before = True
            seen = self._recover(engine, step, seen)
        if step.phase == "press_post" and self.ctx.pressed():
            # The journal already holds this upload's press: running the action again is the one thing
            # this engine must never do (docs/self-healing.md §4).
            bundle = engine._save(step, "unsure_after_post", "Post already pressed in the journal; refusing a second press",
                                  trigger="already_pressed")
            raise StepFailed(step.name, step.phase, "Post already pressed in the journal; refusing a second press",
                             incident_dir=str(bundle) if bundle else None, attempts=engine.attempts)
        need_guard = recovered_before or (seen is not None and seen is not initial_seen)
        guard_seen = seen if (not recovered_before and seen is not None) else None
        current_seen: list[Element] | None = seen if seen is not None else initial_seen
        while True:
            if need_guard:
                current_seen = self._guard(engine, step, seen=guard_seen)
            need_guard = True
            guard_seen = None
            self._action_seen = None
            self.before_seen = current_seen
            try:
                result = step.action()
                break
            except (NonRecoverableStop, StepFailed, AbortPost):
                raise
            except AdbLinkLostError as exc:
                why = f"no ADB link worked for {int(exc.dead_s)} s across all transports"
                engine._note("guard0", "adb_lost", False)
                raise NonRecoverableStop(why, scope="phone", kind="adb_lost") from exc
            except Exception as exc:  # noqa: BLE001 - a recoverable step error is retried, never a press
                if _is_fatal_guard_error(exc):
                    raise
                if getattr(self.ctx.phone, "link_dead_exceeded", lambda: False)():
                    dead_s = float(getattr(self.ctx.phone, "link_dead_seconds", lambda: 120.0)())
                    why = f"no ADB link worked for {int(dead_s)} s across all transports"
                    engine._note("guard0", "adb_lost", False)
                    raise NonRecoverableStop(why, scope="phone", kind="adb_lost") from exc
                pressed = self.ctx.pressed()
                self._log_step_error(step, exc)
                # A post_press step (wait for upload, read link) may recover after the press; it never
                # runs Create or the press action, so recovery here cannot post twice (§4 rule 4).
                if step.phase == "press_post" or (pressed and step.phase != "post_press") or budget <= 0:
                    result_name = "unsure_after_post" if pressed else "failed_before_post"
                    bundle = engine._save(step, result_name, f"{type(exc).__name__}: {exc}", trigger=type(exc).__name__)
                    raise StepFailed(step.name, step.phase, f"{type(exc).__name__}: {exc}",
                                     incident_dir=str(bundle) if bundle else None, attempts=engine.attempts) from exc
                budget -= 1
                seen = self._recover(engine, step, None)
                current_seen = seen
                if not engine._matches(step.expect_before, seen):
                    continue
            finally:
                self.before_seen = None
        action_seen = self._action_seen
        self._action_seen = None
        seen = self._settle(engine, step, step.expect_after, step.settle_after_s, initial=action_seen)
        while seen is None:
            if budget <= 0:
                pressed = self.ctx.pressed()
                result_name = "unsure_after_post" if pressed else "failed_before_post"
                bundle = engine._save(step, result_name, f"never reached '{step.expect_after.name}'",
                                      trigger="expect_after")
                raise StepFailed(step.name, step.phase, f"never reached '{step.expect_after.name}'",
                                 incident_dir=str(bundle) if bundle else None, attempts=engine.attempts)
            budget -= 1
            recovered = engine.recover(step, seen)
            seen = self._settle(engine, step, step.expect_after, step.settle_after_s, initial=recovered)
            if seen is None and step.phase != "press_post" \
                    and (step.phase == "post_press" or not self.ctx.pressed()) \
                    and engine._matches(step.expect_before, recovered):
                engine._note("retry", step.name, False, reason="action is idempotent before Post")
                try:
                    result = step.action()
                except (NonRecoverableStop, StepFailed, AbortPost):
                    raise
                except AdbLinkLostError as exc:
                    why = f"no ADB link worked for {int(exc.dead_s)} s across all transports"
                    engine._note("guard0", "adb_lost", False)
                    raise NonRecoverableStop(why, scope="phone", kind="adb_lost") from exc
                except Exception as exc:  # noqa: BLE001 - counted as a lost attempt, the loop decides next
                    if _is_fatal_guard_error(exc):
                        raise
                seen = self._settle(engine, step, step.expect_after, step.settle_after_s)
        if engine.attempts:
            engine._save(step, "recovered", "recovery ran", trigger="screen")
        self.last_seen = seen if ((step.expect_after is not None or action_seen is not None) and seen is not None) else None
        return result

"""Isolated, bounded cleanup-only owner recovery helper for pinned NSF2 probes.

Not yet wired into `nichebench.py` while live work is in progress. Intended for later
integration inside `run_live`'s `finally` block while `PhoneLock` is still held.

Invariants:
- Requires `lock_held=True` (never waits or touches ADB outside `PhoneLock`).
- Requires a `_PinnedTransportAdbPhone` (`PinnedUsbAdbPhone` or `PinnedVerifiedMdnsAdbPhone`).
- Re-verifies the EXACT same pinned transport (`adb devices -l`) and fresh hardware identity
  (`ro.serialno` + `ro.product.model`) before any cleanup step after link loss.
- Enforces fresh `check_probe_window(now())` before every poll, sleep, and ADB action
  (zero phone use in 05:30-10:00 WIB).
- Performs ONLY sanctioned cleanup actions: detach screen, restore original screen timeout
  (with readback check), return to User 0, stop User 11 ONLY after verified User 0 return,
  and restore `Asia/Jakarta` timezone.
- Never reconnects to another transport, never touches Samsung or another Android user,
  and never swallows failure or pretends success.
"""

from __future__ import annotations

import subprocess
import time
from contextlib import nullcontext
from dataclasses import dataclass, field
from datetime import datetime, time as wall_time, timedelta
from typing import Callable

from .. import adb as adb_mod
from .. import timezone
from ..spaces import restore_screen_timeout
from ..window import OutsideWindow, WIB
from .base import SessionCutoff
from .probe_device import (
    PINNED_USER,
    _PinnedTransportAdbPhone,
    select_pinned_transport_serial,
)

MAX_RECOVERY_WAIT_S = 60.0
DEFAULT_RECOVERY_WAIT_S = 35.0
DEFAULT_RECOVERY_POLL_S = 1.5
DEFAULT_RECOVERY_ATTEMPTS = 20


def _check_probe_window(moment: datetime) -> None:
    if wall_time(5, 30) <= moment.astimezone(WIB).time() < wall_time(10):
        raise OutsideWindow("nichebench must leave the phone free from 05:30 to 10:00 WIB")


def _room_until(moment: datetime) -> datetime:
    moment = moment.astimezone(WIB)
    next_start = moment.replace(hour=5, minute=30, second=0, microsecond=0)
    return next_start if moment < next_start else next_start + timedelta(days=1)


def _current_user(phone) -> int:
    user = phone.shell("am get-current-user").strip()
    if not user.isdigit():
        raise SessionCutoff("user_guard", "Android user is unreadable")
    return int(user)


@dataclass
class CleanupRecoveryResult:
    """Explicit outcome of bounded cleanup recovery (never pretends success)."""

    ok: bool
    owner_restored: bool
    user11_stopped: bool
    timeout_restored: bool
    timezone_restored: bool
    attempts: int = 0
    reason: str = ""
    errors: list[dict[str, str]] = field(default_factory=list)


def _cleanup_guard_ctx(phone):
    guard = getattr(phone, "guard", None)
    cleanup_fn = getattr(guard, "cleanup", None)
    return cleanup_fn() if callable(cleanup_fn) else nullcontext()


def _verify_exact_transport_and_hardware(
    phone: _PinnedTransportAdbPhone,
    *,
    expected_transport: str,
    expected_kind: str,
    expected_serial: str,
    expected_model: str,
    now: Callable[[], datetime],
    timeout: float = 4.0,
) -> bool:
    """Confirm the exact same pinned transport is online and passes uncached `getprop` checks."""
    phone._assert_pinned()
    if (
        phone.serial != expected_transport
        or phone.pinned_transport != expected_transport
        or phone.transport_kind != expected_kind
        or phone.pinned_serial != expected_serial
        or phone.pinned_model != expected_model
    ):
        raise SessionCutoff("device_guard", "pinned transport identity changed during cleanup recovery")
    _check_probe_window(now())
    try:
        done = adb_mod.subprocess.run(
            [str(phone.adb), "devices", "-l"],
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except (subprocess.SubprocessError, OSError):
        return False
    if done.returncode != 0:
        return False
    try:
        found_serial, found_kind = select_pinned_transport_serial(
            done.stdout or "",
            pinned_serial=expected_serial,
            pinned_model=expected_model,
            allow_verified_mdns=(expected_kind == "verified_mdns"),
            prefer_transport=expected_transport if expected_kind == "verified_mdns" else "",
        )
    except SessionCutoff:
        return False
    if found_serial != expected_transport or found_kind != expected_kind:
        return False
    if expected_kind == "verified_mdns" or getattr(phone, "_verify_identity_on_relink", True):
        _check_probe_window(now())
        try:
            with _cleanup_guard_ctx(phone):
                phone.verify_hardware_identity(timeout=timeout)
        except OutsideWindow:
            raise
        except SessionCutoff as exc:
            msg = str(exc).lower()
            if "does not match" in msg or "forbidden" in msg or "invariant violated" in msg:
                raise
            return False
        except (subprocess.SubprocessError, OSError, RuntimeError):
            return False
    # Exact same transport and fresh hardware identity confirmed; clear stale link-dead timer.
    phone._mark_link_ok()
    return True


def _restore_and_verify_timeout(phone: _PinnedTransportAdbPhone, previous_timeout: str) -> None:
    restore_screen_timeout(phone, PINNED_USER, previous_timeout)
    if previous_timeout.isdigit():
        actual = phone.shell(f"settings --user {PINNED_USER} get system screen_off_timeout", timeout=10).strip()
        if actual != previous_timeout:
            raise RuntimeError(f"screen timeout not restored (got {actual!r}, want {previous_timeout!r})")


def _stop_user11_verified(
    phone: _PinnedTransportAdbPhone,
    *,
    now: Callable[[], datetime],
    sleep: Callable[[float], None],
) -> None:
    """Stop User 11 and confirm via `cmd user list` (fail closed if unreadable, empty, or unparseable)."""
    from ..adb import _is_fatal_adb_guard

    last_reason = f"User {PINNED_USER} remained running after stop-user"
    for attempt in range(3):
        _check_probe_window(now())
        phone.stop_user(PINNED_USER)
        try:
            listed = phone.shell("cmd user list", timeout=8) or ""
        except Exception as exc:  # noqa: BLE001
            if _is_fatal_adb_guard(exc):
                raise
            last_reason = f"could not verify User {PINNED_USER} stopped via cmd user list: {type(exc).__name__}"
            if attempt < 2:
                sleep(0.3)
            continue
        if not listed.strip():
            last_reason = f"cmd user list returned empty output while verifying User {PINNED_USER} stop"
            if attempt < 2:
                sleep(0.3)
            continue
        users = adb_mod.parse_users(listed)
        if not users:
            last_reason = f"cmd user list output was unparseable while verifying User {PINNED_USER} stop"
            if attempt < 2:
                sleep(0.3)
            continue
        if not any(u.id == PINNED_USER and u.running for u in users):
            return
        last_reason = f"User {PINNED_USER} remained running after stop-user"
        if attempt < 2:
            sleep(0.3)
    raise RuntimeError(last_reason)


def _is_retryable_cleanup_exc(exc: BaseException) -> bool:
    from ..ui import _is_fatal_guard_error

    if _is_fatal_guard_error(exc):
        return False
    if isinstance(exc, (RuntimeError, OSError, subprocess.SubprocessError)):
        return True
    mod = (getattr(type(exc), "__module__", "") or "").lower()
    return mod.startswith(("uiautomator2", "adbutils", "http.client", "urllib3", "requests"))


def _return_owner_verified(
    phone: _PinnedTransportAdbPhone,
    *,
    now: Callable[[], datetime],
    clock: Callable[[], float],
    deadline_mono: float,
    sleep: Callable[[float], None],
) -> None:
    _check_probe_window(now())
    active = _current_user(phone)
    if active not in {0, PINNED_USER}:
        raise SessionCutoff("user_guard", f"another Android user ({active}) is active")
    if active == PINNED_USER:
        _check_probe_window(now())
        phone.switch_user(0)
    for _ in range(20):
        _check_probe_window(now())
        if _current_user(phone) == 0:
            return
        remaining = deadline_mono - float(clock())
        if remaining <= 0.0:
            raise RuntimeError("could not verify User 0 before cleanup deadline")
        cur = now()
        room_s = max(0.0, (_room_until(cur) - cur).total_seconds())
        if room_s <= 0.0:
            _check_probe_window(now())
            raise OutsideWindow("posting window reached during User 0 verification")
        sleep(min(0.5, remaining, room_s))
    raise RuntimeError("could not verify User 0")


def recover_probe_cleanup(
    phone: _PinnedTransportAdbPhone,
    *,
    screen=None,
    switched: bool,
    previous_timeout: str | None,
    zone_changed: bool,
    events: list[dict],
    lock_held: bool,
    now: Callable[[], datetime] = lambda: datetime.now(WIB),
    clock: Callable[[], float] | None = None,
    sleep: Callable[[float], None] = time.sleep,
    max_wait_s: float = DEFAULT_RECOVERY_WAIT_S,
    poll_s: float = DEFAULT_RECOVERY_POLL_S,
    max_attempts: int = DEFAULT_RECOVERY_ATTEMPTS,
) -> CleanupRecoveryResult:
    """Bounded cleanup-only owner restoration over the exact same pinned transport.

    Must only be called while `PhoneLock` is held (`lock_held=True`). Never reconnects to
    another transport, never touches Samsung or another Android user, never runs in
    05:30-10:00 WIB, and never swallows failure or pretends success.
    """
    if lock_held is not True:
        raise SessionCutoff("lock_guard", "cleanup recovery requires an active phone lock")
    if not isinstance(phone, _PinnedTransportAdbPhone):
        raise SessionCutoff("device_guard", "cleanup recovery requires a pinned probe phone")
    phone._assert_pinned()

    mono_clock = clock if clock is not None else getattr(phone, "_clock", time.monotonic)
    bounded_wait = min(MAX_RECOVERY_WAIT_S, max(0.1, float(max_wait_s)))
    bounded_poll = max(0.05, float(poll_s))
    bounded_attempts = max(1, int(max_attempts))

    expected_transport = phone.pinned_transport
    expected_kind = phone.transport_kind
    expected_serial = phone.pinned_serial
    expected_model = phone.pinned_model

    need_timeout = bool(switched and previous_timeout is not None)
    need_owner = bool(switched)
    need_stop = bool(switched)
    need_zone = bool(zone_changed)

    timeout_restored = not need_timeout
    owner_restored = not need_owner
    user11_stopped = not need_stop
    timezone_restored = not need_zone

    errors: list[dict[str, str]] = []
    reason = ""
    attempts = 0
    screen_detached = screen is None

    def _record_error(action: str, err_name: str) -> None:
        row = {"t": "cleanup_error", "action": action, "error": err_name}
        errors.append(row)
        events.append(row)

    def _done() -> bool:
        return timeout_restored and owner_restored and user11_stopped and timezone_restored

    try:
        _check_probe_window(now())
    except OutsideWindow:
        reason = "outside_window"
        _record_error("window check", "OutsideWindow")
        if not screen_detached:
            _record_error("detach screen", reason)
        if not timeout_restored:
            _record_error("restore screen timeout", reason)
        if not owner_restored:
            _record_error("return to User 0", reason)
        if not user11_stopped:
            _record_error("stop User 11", "user0_unverified" if not owner_restored else reason)
        if not timezone_restored:
            _record_error("restore Jakarta time", reason)
        return CleanupRecoveryResult(
            ok=False,
            owner_restored=owner_restored,
            user11_stopped=user11_stopped,
            timeout_restored=timeout_restored,
            timezone_restored=timezone_restored,
            attempts=0,
            reason=reason,
            errors=errors,
        )

    if not screen_detached:
        closer = getattr(screen, "close", None) or getattr(screen, "detach", None)
        if callable(closer):
            try:
                closer()
            except Exception as exc:  # noqa: BLE001 - dead u2 on cleanup should not poison owner restoration
                events.append({"t": "cleanup_warning", "action": "detach screen", "error": type(exc).__name__})
        screen_detached = True

    if _done():
        return CleanupRecoveryResult(
            ok=not errors,
            owner_restored=owner_restored,
            user11_stopped=user11_stopped,
            timeout_restored=timeout_restored,
            timezone_restored=timezone_restored,
            attempts=0,
            reason="" if not errors else "detach_error",
            errors=errors,
        )

    deadline_mono = float(mono_clock()) + bounded_wait

    for attempt in range(1, bounded_attempts + 1):
        attempts = attempt
        cur = now()
        try:
            _check_probe_window(cur)
        except OutsideWindow:
            reason = "outside_window"
            _record_error("window check", "OutsideWindow")
            break
        room_s = max(0.0, (_room_until(cur) - cur).total_seconds())
        if room_s <= 0.0:
            reason = "outside_window"
            _record_error("window check", "OutsideWindow")
            break

        remaining = deadline_mono - float(mono_clock())
        if attempt > 1 and remaining <= 0.0:
            break
        verify_timeout = min(4.0, max(0.25, min(max(0.25, remaining), room_s)))
        try:
            verified = _verify_exact_transport_and_hardware(
                phone,
                expected_transport=expected_transport,
                expected_kind=expected_kind,
                expected_serial=expected_serial,
                expected_model=expected_model,
                now=now,
                timeout=verify_timeout,
            )
        except OutsideWindow:
            reason = "outside_window"
            _record_error("window check", "OutsideWindow")
            break
        except SessionCutoff as exc:
            reason = exc.reason_code or "session_cutoff"
            _record_error("cleanup guard", exc.reason_code or type(exc).__name__)
            break

        if verified:
            try:
                with _cleanup_guard_ctx(phone):
                    if switched:
                        _check_probe_window(now())
                        active_before = _current_user(phone)
                        if active_before not in {0, PINNED_USER}:
                            raise SessionCutoff("user_guard", f"another Android user ({active_before}) is active")
                        if active_before != 0:
                            owner_restored = False
                    if not timeout_restored and previous_timeout is not None:
                        _check_probe_window(now())
                        _restore_and_verify_timeout(phone, previous_timeout)
                        timeout_restored = True
                    if not owner_restored:
                        _return_owner_verified(
                            phone,
                            now=now,
                            clock=mono_clock,
                            deadline_mono=deadline_mono,
                            sleep=sleep,
                        )
                        owner_restored = True
                    if not user11_stopped and owner_restored:
                        _stop_user11_verified(phone, now=now, sleep=sleep)
                        user11_stopped = True
                    if not timezone_restored and (not switched or (owner_restored and user11_stopped)):
                        _check_probe_window(now())
                        timezone.set_zone(phone, timezone.JAKARTA)
                        timezone_restored = True
            except OutsideWindow:
                reason = "outside_window"
                _record_error("window check", "OutsideWindow")
                break
            except SessionCutoff as exc:
                reason = exc.reason_code or "session_cutoff"
                _record_error("cleanup guard", exc.reason_code or type(exc).__name__)
                break
            except Exception as exc:  # noqa: BLE001 - retry transient transport/u2/adbutils errors
                if not _is_retryable_cleanup_exc(exc):
                    raise
                reason = type(exc).__name__
        else:
            reason = "transport_unavailable"

        if _done():
            reason = ""
            break

        if attempt >= bounded_attempts:
            break
        remaining = deadline_mono - float(mono_clock())
        if remaining <= 0.0:
            break
        cur = now()
        try:
            _check_probe_window(cur)
        except OutsideWindow:
            reason = "outside_window"
            _record_error("window check", "OutsideWindow")
            break
        room_s = max(0.0, (_room_until(cur) - cur).total_seconds())
        if room_s <= 0.0:
            reason = "outside_window"
            _record_error("window check", "OutsideWindow")
            break
        sleep(min(bounded_poll, remaining, room_s))

    if not _done():
        err_label = reason or "cleanup_incomplete"
        if not timeout_restored:
            _record_error("restore screen timeout", err_label)
        if not owner_restored:
            _record_error("return to User 0", err_label)
        if not user11_stopped:
            _record_error("stop User 11", "user0_unverified" if not owner_restored else err_label)
        if not timezone_restored:
            _record_error("restore Jakarta time", err_label)

    return CleanupRecoveryResult(
        ok=_done() and not errors,
        owner_restored=owner_restored,
        user11_stopped=user11_stopped,
        timeout_restored=timeout_restored,
        timezone_restored=timezone_restored,
        attempts=attempts,
        reason="" if (_done() and not errors) else (reason or "cleanup_incomplete"),
        errors=errors,
    )

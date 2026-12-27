"""The `robot` command (PLAN section 8.1, section 8.2).

One command, JSON events on stdout, human logs on stderr, so ClipMaker can start it and read lines. In step 1 it
is run by hand:

    python -m robotapp.cli doctor
    python -m robotapp.cli provision --space-name "US 1" --proxy-id <chameleon proxy id>
    python -m robotapp.cli login tiktok --user 11 --profile-id <id> --email <address>
    python -m robotapp.cli post tiktok --user 11 --video C:\\clips\\x.mp4 --caption "..." --hashtags "#x"

Every command that touches the phone takes the shared lock first and refuses outside 06:00-10:00 WIB.
"""

from __future__ import annotations

import argparse
import calendar
import json
import logging
import os
import random
import re
import sqlite3
import subprocess
import sys
import time
import uuid
from contextlib import ExitStack, nullcontext
from datetime import date, datetime
from pathlib import Path

from . import doctor, timezone
from .adb import AdbLinkLostError, AdbPhone
from .apk import ApkRejected, install as install_apk, install_bundle, verify as verify_apk
from .config import REPO_ROOT, Settings
from .errors import NeedsCode, NeedsHuman, NonRecoverableStop, RobotError
from .fake import FakePhone, fake_account_guard, fake_guard, fake_swap_guard, fake_warmup_guard
from .health import HealthConfig, PreflightResult, attach_in_run_health_guard, close_idle_owner_apps, leave_frozen_app, preflight_health_check, reclaim_space_idle_bloat
from .journal import ABORTED_BEFORE_SUBMIT, Journal, write_status
from .log import setup
from .login.common import (
    DevloopCodeReader,
    account_in_space,
    check_account_allowed,
    is_devloop_email,
    normalize_auth_method,
    require_google_account_in_space,
    resolve_gmail_secret,
    resolve_secret,
    resolve_tiktok_auth_method,
)
from .media import find_media_uri, push_video, video_length
from .post.base import FAILED, PostResult, PostSpec, split_caption
from .post.tiktok import TikTokPoster, tiktok_package
from .secrets import Chameleon, ChameleonError
from .spaces import (
    SPACE_PACKAGES,
    Spaces,
    restore_screen_timeout,
    restore_stock_ime,
    silence_bloatware,
    wake_screen_stealth,
)
from .ui import U2Screen
from .vpn import Proxy, always_on, bind_proxy, build_config, import_profile, serve_once, vpn_state
from .window import (
    BUILD_MODE_ENV,
    LockHeld,
    OutsideWindow,
    PhoneLock,
    WindowGuard,
    build_mode,
    describe,
    describe_account,
    describe_swap,
    describe_warmup,
    in_account_window,
    in_warmup_window,
    in_window,
    prep_mode,
    seconds_left,
    swap_window_allowed,
    warmup_seconds_left,
)

log = logging.getLogger("robotapp")

EXIT_OK, EXIT_ERROR, EXIT_NEEDS, EXIT_OUTSIDE, EXIT_LOCKED = 0, 1, 2, 3, 4


def emit(event: dict) -> None:
    line = json.dumps(event, ensure_ascii=False)
    try:
        print(line, flush=True)
    except UnicodeEncodeError:
        try:
            print(json.dumps(event, ensure_ascii=True), flush=True)
        except OSError as exc:
            log.warning("stdout unavailable while emitting %s: %s", event.get("t") or event.get("name"), exc)
            _log_event(line)
    except OSError as exc:
        # Windows raises OSError(22, Invalid argument) or BrokenPipeError if the caller closed stdout
        # (2026-12-03 06:18: crashed hold() and dropped space 10 back to user 0 mid-upload).
        log.warning("stdout unavailable while emitting %s: %s", event.get("t") or event.get("name"), exc)
        _log_event(line)


def _log_event(line: str) -> None:
    """When stdout is gone the event goes to the log instead. 2026-12-13: four VPN rebuilds failed and the
    events that said why (``vpn not up`` + detail) were thrown away, so the cause could not be read."""
    try:
        log.info("event: %s", line[:600])
    except Exception:  # noqa: BLE001 - logging must never break the robot
        pass


def resolve_transports(settings: Settings, emit_event: bool = True) -> tuple[str, list[str]]:
    """Resolve the active ADB serial AND the full pool of working/candidate transports for this phone.

    Order: already-online configured serial, already-online USB serial, cached working transports
    (`data/transports.json`), mDNS, fast LAN `:5555` fallback (identity-verified via `devices -l`),
    then cable fallback. Transport only (never a phone shell command), so safe before 06:00.
    """
    from .reconnect import Reconnector, load_transport_cache

    cache_path = settings.data_dir / "transports.json"
    _, cached_model = load_transport_cache(cache_path)
    reconnector = Reconnector(settings.adb, cache_path=cache_path, lan_scan=True, expected_model=cached_model)
    pool = reconnector.discover_transports(settings.serial, usb_serial=settings.usb_serial)
    devs = reconnector.devices()
    long_devs = reconnector.devices_long()

    def _matches(cand: str) -> bool:
        return reconnector._matches_this_phone(cand, usb_serial=settings.usb_serial, long_map=long_devs)[0]

    if devs.get(settings.serial) == "device" and _matches(settings.serial):
        reconnector.remember([settings.serial])
        return settings.serial, pool
    # The robot phone on the cable: independent of whatever network this laptop is on.
    if settings.usb_serial and devs.get(settings.usb_serial) == "device" and _matches(settings.usb_serial):
        if emit_event:
            emit({"t": "info", "name": "serial", "configured": settings.serial, "using": settings.usb_serial, "transports": pool})
        return settings.usb_serial, pool
    # Any already-online transport from our discovered pool (e.g. phone's new DHCP IP on :5555).
    for cand in pool:
        if devs.get(cand) == "device" and _matches(cand):
            reconnector.remember([cand])
            if cand != settings.serial and emit_event:
                emit({"t": "info", "name": "serial", "configured": settings.serial, "using": cand, "transports": pool})
            return cand, pool
    serial = reconnector.reconnect(settings.serial, usb_serial=settings.usb_serial, known=pool)
    if not serial or not reconnector._matches_this_phone(serial, usb_serial=settings.usb_serial)[0]:
        raise RobotError("no verified robot phone transport is available")
    if serial not in pool:
        pool.insert(0, serial)
    reconnector.remember([serial])
    if serial != settings.serial and emit_event:
        emit({"t": "info", "name": "serial", "configured": settings.serial, "using": serial, "transports": pool})
    return serial, pool


def resolve_serial(settings: Settings, emit_event: bool = True) -> str:
    """The serial to talk to: the configured one, the robot phone on USB, or whatever mDNS found."""
    serial, _ = resolve_transports(settings, emit_event=emit_event)
    return serial


def build(args: argparse.Namespace, settings: Settings, *, mode: str = "post", sync_wifi: bool = True):
    """The phone and the screen for this run: the real ones, or the fakes with `--fake`."""
    if args.fake:
        if mode == "warmup":
            guard = fake_warmup_guard()
        elif mode == "account":
            guard = fake_account_guard()
        elif mode == "swap":
            guard = fake_swap_guard()
        else:
            guard = fake_guard()
        phone = FakePhone(guard=guard)
        return phone, None
    from .reconnect import load_transport_cache

    serial, pool = resolve_transports(settings, emit_event=not getattr(args, "json", False))
    cache_path = settings.data_dir / "transports.json"
    _, cached_model = load_transport_cache(cache_path)
    phone = AdbPhone(
        settings.adb,
        serial,
        guard=WindowGuard(mode=mode),
        usb_serial=settings.usb_serial,
        configured_serial=settings.serial,
        expected_model=cached_model,
        transports=pool,
        transport_cache=cache_path,
        persistent_socket=bool(getattr(settings, "adb_persistent_socket", False)),
    )
    if sync_wifi:
        phone.sync_wifi_if_needed()
    return phone, phone.serial


def screen_for(phone, settings: Settings, *, input_driver=None, platform: str = ""):
    """The screen for the phone we are actually talking to (`phone.serial` is the resolved one)."""
    if isinstance(phone, FakePhone):
        from .fake import FakeScreen

        return FakeScreen()
    _close_popups(phone)
    backend = (os.environ.get("ROBOTAPP_SCREEN_BACKEND") or getattr(settings, "screen_backend", "u2") or "u2").strip().lower()
    if backend == "vision":
        from .vision_screen import VisionScreen

        return VisionScreen.connect(
            phone.serial,
            phone=phone,
            guard=getattr(phone, "guard", None),
            input_driver=input_driver,
            adb=settings.adb,
            platform=platform,
        )
    return U2Screen.connect(
        phone.serial,
        guard=getattr(phone, "guard", None),
        input_driver=input_driver,
        phone=phone,
    )


def _close_popups(phone) -> None:
    """System pop-ups (USB chooser, ANR box) block uiautomator2: close them with adb first."""
    try:
        closed = phone.close_system_dialogs()
        if closed:
            log.info("closed system pop-ups with adb: %s", closed)
    except Exception as exc:  # noqa: BLE001 - best effort, never stop a sitting for it
        from .adb import _is_fatal_adb_guard

        if _is_fatal_adb_guard(exc):
            raise
        log.warning("could not close system pop-ups: %s", exc)


def require_window(mode: str = "post") -> None:
    if mode == "warmup":
        if in_warmup_window():
            return
        if build_mode():
            log.warning(
                "BUILD MODE is on (%s=1): using the phone at %s, outside 00:00-05:00 WIB. "
                "Unset it before any other script shares this phone.",
                BUILD_MODE_ENV,
                datetime.now().strftime("%H:%M"),
            )
            return
        raise OutsideWindow(
            f"it is {datetime.now().strftime('%H:%M')} WIB and warmup only works 00:00-05:00 ({describe_warmup()})"
        )
    if mode == "swap":
        if swap_window_allowed():
            return
        raise OutsideWindow(
            f"it is {datetime.now().strftime('%H:%M')} WIB and slot swap is blocked during 05:30-10:00 WIB ({describe_swap()})"
        )
    if mode == "account":
        if in_account_window():
            return
        if build_mode():
            log.warning(
                "BUILD MODE is on (%s=1): using the phone at %s, outside 10:00-23:30 WIB. "
                "Unset it before any other script shares this phone.",
                BUILD_MODE_ENV,
                datetime.now().strftime("%H:%M"),
            )
            return
        raise OutsideWindow(
            f"it is {datetime.now().strftime('%H:%M')} WIB and account tasks only work 10:00-23:30 ({describe_account()})"
        )
    if in_window():
        return
    if prep_mode():
        log.info("prep mode: pre-flight phone checks at %s (no post is ever pressed)", datetime.now().strftime("%H:%M"))
        return
    if build_mode():
        log.warning(
            "BUILD MODE is on (%s=1): using the phone at %s, outside 06:00-10:00. "
            "Unset it before any other script shares this phone.",
            BUILD_MODE_ENV,
            datetime.now().strftime("%H:%M"),
        )
        return
    raise OutsideWindow(
        f"it is {datetime.now().strftime('%H:%M')} WIB and the robot only works 06:00-10:00 ({describe()})"
    )


def enter_space(phone, user: int) -> None:
    """The screen only shows one user at a time: to read a space's screen, that space must be in front."""
    if phone.current_user() == user:
        if user != 0:
            _wake_screen(phone)
            silence_bloatware(phone, user)
        return
    if user != 0:
        try:
            phone.start_user(user)
        except Exception as exc:  # noqa: BLE001 - best effort; switch_user may start it too
            log.warning("could not start user %s before switching: %s", user, exc)
    phone.switch_user(user)
    deadline = time.monotonic() + 15.0
    delay = 0.15
    while True:
        if phone.current_user() == user:
            time.sleep(0.25)  # brief settle before wake/popup check
            _wake_screen(phone)
            _close_popups(phone)
            if user != 0:
                silence_bloatware(phone, user)
            return
        if time.monotonic() >= deadline:
            break
        time.sleep(delay)
        delay = min(1.0, delay * 1.7)
    raise RobotError(f"could not switch the phone to user {user}")


def _wake_screen(phone) -> None:
    """Wake the display WITHOUT `svc power stayon true` (keeps `stay_on_while_plugged_in=0`)."""
    wake_screen_stealth(phone)


def _phone_cleanup(phone):
    """Return a context manager that allows teardown ADB calls even if the window just closed."""
    guard = getattr(phone, "guard", None)
    cleanup = getattr(guard, "cleanup", None)
    return cleanup() if callable(cleanup) else nullcontext()


def _running_secondary_users(phone) -> list[int]:
    """Return sorted IDs of secondary Android users that are still running."""
    return sorted(u.id for u in phone.users() if not u.owner and u.running)


def _read_active_user(phone) -> int | None:
    reader = getattr(phone, "read_current_user", None)
    if callable(reader):
        return reader()
    val = phone.current_user()
    return int(val) if isinstance(val, int) and not isinstance(val, bool) else None


def leave_space(phone, *, max_stop_attempts: int = 4, settle_polls: int = 4) -> bool:
    """Leave the phone the way other scripts expect it (section 9): owner user 0 in front, zero secondary spaces running.

    2026-12-10: `am stop-user -f` is asynchronous and can fail silently if run while `switch-user 0` is still
    settling, leaving a secondary space `running` in the background. Poll until `current_user == 0`, retry
    stopping running secondary users with short settle waits, and verify both conditions before returning.
    """
    with _phone_cleanup(phone):
        owner_front = False
        try:
            cur = _read_active_user(phone)
            if cur != 0:
                phone.switch_user(0)
                deadline = time.monotonic() + 10.0
                delay = 0.12
                while True:
                    if _read_active_user(phone) == 0:
                        owner_front = True
                        break
                    if time.monotonic() >= deadline:
                        owner_front = False
                        break
                    time.sleep(delay)
                    delay = min(0.8, delay * 1.7)
            else:
                owner_front = True
        except Exception as exc:  # noqa: BLE001 - never mask the job's own result
            log.warning("could not switch back to the owner user: %s", exc)

        if not owner_front:
            log.warning("leave_space: owner user 0 is not confirmed in front; refusing to stop active secondary user")
            return False

        remaining: list[int] = []
        try:
            remaining = _running_secondary_users(phone)
            for attempt in range(max(1, int(max_stop_attempts))):
                if not remaining:
                    break
                for uid in remaining:
                    try:
                        phone.stop_user(uid)
                    except Exception as exc:  # noqa: BLE001 - retry on next pass
                        log.warning("could not stop secondary user %s (try %d): %s", uid, attempt + 1, exc)
                    if attempt >= 1 and hasattr(phone, "shell"):
                        try:
                            phone.shell(f"am stop-user -w -f {uid}", timeout=15)
                        except Exception:  # noqa: BLE001 - -w may not exist on minimal stubs
                            pass
                settle_delay = 0.15
                for _ in range(max(1, int(settle_polls))):
                    remaining = _running_secondary_users(phone)
                    if not remaining:
                        break
                    time.sleep(settle_delay)
                    settle_delay = min(0.8, settle_delay * 1.8)
            if remaining:
                log.warning("secondary space(s) still running after leave_space: %s", remaining)
        except Exception as exc:  # noqa: BLE001 - never mask the job's own result
            log.warning("could not list/stop secondary users: %s", exc)
            return False
        return owner_front and not remaining


def _cleanup_space(
    phone,
    *,
    screen=None,
    restore_tz: bool = False,
    stop_packages: tuple[str, ...] = (),
    user: int = 0,
    reset_stayon: bool = True,
    allow_relink_past_limit: bool = False,
) -> None:
    """Safe teardown in strict order: detach screen -> stop apps -> stayon=0 -> leave_space -> Jakarta TZ.

    Switching back to User 0 and stopping secondary spaces BEFORE restoring Asia/Jakarta ensures no
    running US social app ever observes a sudden 12-hour timezone jump. Runs under `_phone_cleanup`
    so a run finishing past 10:00 / 05:00 / 23:30 never strands the phone in a secondary space.
    """
    if screen is not None:
        closer = getattr(screen, "close", None) or getattr(screen, "detach", None)
        if callable(closer):
            try:
                closer()
            except Exception:  # noqa: BLE001
                pass
    try:
        if getattr(phone, "link_dead_exceeded", lambda: False)():
            relinked = False
            if allow_relink_past_limit:
                relinker = getattr(phone, "_relink", None)
                if callable(relinker):
                    try:
                        relinked = bool(relinker())
                    except Exception:  # noqa: BLE001
                        relinked = False
            if not relinked:
                log.warning("cleanup_space: ADB link dead past limit; skipping teardown commands so no in-flight upload is killed")
                return
        with _phone_cleanup(phone):
            from .adb import batch_shell

            pre_cmds = [f"am force-stop --user {user} {pkg}" for pkg in stop_packages if user != 0 and pkg]
            if reset_stayon:
                pre_cmds.extend(["svc power stayon false", "settings --user 0 put global stay_on_while_plugged_in 0"])
            if pre_cmds and batch_shell(phone, pre_cmds, timeout=15) is None:
                if user != 0:
                    for pkg in stop_packages:
                        if not pkg:
                            continue
                        try:
                            phone.force_stop(pkg, user)
                        except Exception:  # noqa: BLE001
                            pass
                if reset_stayon:
                    for cmd in ("svc power stayon false", "settings --user 0 put global stay_on_while_plugged_in 0"):
                        try:
                            phone.shell(cmd, timeout=10)
                        except Exception:  # noqa: BLE001 - best effort; never mask the job's own result
                            pass
            left_ok = leave_space(phone)
            if restore_tz:
                if left_ok is False:
                    log.warning("cleanup_space: skipping Jakarta timezone restore because User 0/space teardown was incomplete")
                else:
                    try:
                        if phone.timezone() != timezone.JAKARTA:
                            timezone.to_jakarta(phone)
                    except Exception:  # noqa: BLE001
                        pass
    finally:
        phone_close = getattr(phone, "close", None)
        if callable(phone_close):
            try:
                phone_close()
            except Exception:  # noqa: BLE001
                pass


def _cool_secondary_space(
    phone,
    user: int,
    reconnect_screen,
    emit,
    *,
    target_c: float = 38.8,
    relaxed_c: float = 39.1,
    max_polls: int = 24,
    poll_s: float = 15.0,
    sleep=time.sleep,
):
    """Park on User 0 with secondary spaces stopped between dry-run posts until battery heat drops."""
    leave_space(phone)
    for pkg in ("com.ss.android.ugc.trill", "com.google.android.youtube"):
        try:
            phone.force_stop(pkg, 0)
        except Exception:  # noqa: BLE001
            pass
    for command in ("svc power stayon false", "input keyevent KEYCODE_SLEEP"):
        try:
            phone.shell(command, timeout=10)
        except Exception:  # noqa: BLE001
            pass
    seen_c: list[float] = []
    for poll in range(max_polls):
        if poll == 2:
            for pkg in ("com.ss.android.ugc.trill", "com.google.android.youtube"):
                try:
                    phone.force_stop(pkg, 0)
                except Exception:  # noqa: BLE001
                    pass
        try:
            bat = phone.battery()
        except Exception:  # noqa: BLE001
            break
        goal = target_c if poll < 12 else relaxed_c
        emit({"t": "info", "name": "cooling between posts", "temp_c": bat.temperature_c, "target_c": goal})
        if bat.temperature_c <= goal:
            break
        seen_c.append(bat.temperature_c)
        # [NFP] 2026-12-13: a phone that is hot all over (case, room) stops falling. Waiting out the full 6 minutes
        # then cost 12 of 21 minutes in a sitting and cooled nothing. After one minute with no real fall, go on:
        # the hard heat stop (46.5 C) and the next battery check still guard the phone.
        if len(seen_c) >= 5 and seen_c[-5] - seen_c[-1] < 0.4:
            emit({"t": "info", "name": "cooling stopped: the phone is no longer cooling", "temp_c": bat.temperature_c})
            break
        sleep(poll_s)
    _wake_screen(phone)
    try:
        phone.shell("wm dismiss-keyguard", timeout=10)
    except Exception:  # noqa: BLE001
        pass
    for pkg in ("com.ss.android.ugc.trill", "com.google.android.youtube"):
        try:
            phone.force_stop(pkg, 0)
        except Exception:  # noqa: BLE001
            pass
    enter_space(phone, user)
    sleep(2.0)
    return reconnect_screen() if reconnect_screen is not None else None


def _cool_screen_off(
    phone,
    emit,
    *,
    target_c: float = 40.5,
    max_polls: int = 20,
    poll_s: float = 15.0,
    sleep=time.sleep,
) -> None:
    """Cool the phone in-place with the screen off between live apps without leaving the space (P5)."""
    for command in ("svc power stayon false", "input keyevent KEYCODE_SLEEP"):
        try:
            phone.shell(command, timeout=10)
        except Exception:  # noqa: BLE001
            pass
    try:
        for _ in range(max_polls):
            try:
                bat = phone.battery()
            except Exception:  # noqa: BLE001
                break
            emit({"t": "info", "name": "cooling screen off", "temp_c": bat.temperature_c, "target_c": target_c})
            if bat.temperature_c <= target_c:
                break
            sleep(poll_s)
    finally:
        _wake_screen(phone)


def _close_preflight_resources(*, phone=None, screen=None, journal: Journal | None = None) -> None:
    """Close screen, phone, and journal cleanly when preflight health skips before entering a space."""
    if screen is not None:
        closer = getattr(screen, "close", None) or getattr(screen, "detach", None)
        if callable(closer):
            try:
                closer()
            except Exception:  # noqa: BLE001
                pass
    if phone is not None:
        phone_close = getattr(phone, "close", None)
        if callable(phone_close):
            try:
                phone_close()
            except Exception:  # noqa: BLE001
                pass
    if journal is not None:
        try:
            journal.close()
        except Exception:  # noqa: BLE001
            pass


def _journal_upload_protection(
    settings: Settings,
    *,
    journal: Journal | None = None,
    exclude_job_id: str = "",
) -> tuple[set[str], set[int]]:
    """Query the journal for active or `unsure_after_post` uploads so self-heal never kills them."""
    if journal is not None:
        try:
            return journal.active_upload_protection(exclude_job_id=exclude_job_id)
        except Exception:  # noqa: BLE001
            return set(), set()
    db_path = getattr(settings, "db_path", None)
    if db_path is None or not Path(db_path).exists():
        return set(), set()
    tmp_journal: Journal | None = None
    try:
        tmp_journal = Journal(Path(db_path))
        return tmp_journal.active_upload_protection(exclude_job_id=exclude_job_id)
    except Exception:  # noqa: BLE001
        return set(), set()
    finally:
        if tmp_journal is not None:
            try:
                tmp_journal.close()
            except Exception:  # noqa: BLE001
                pass


# -- commands --------------------------------------------------------------------------------------
def _run_preflight_health(
    phone,
    settings: Settings,
    *,
    target_user: int | None,
    emit_fn=emit,
    screen=None,
    journal: Journal | None = None,
    job_id: str = "",
    brand: str = "",
    platform: str = "",
    profile_id: str = "",
    is_fake: bool = False,
) -> PreflightResult:
    """Run preflight phone health guard before a run; emit a `needs` event if unhealthy."""
    cfg = getattr(settings, "health", None) or HealthConfig()
    if (
        isinstance(phone, FakePhone)
        and not phone.responses
        and not phone.focus
        and (phone.battery_temp / 10.0) < cfg.max_temp_c
        and phone.battery_level >= cfg.min_battery_pct
    ):
        from .health import HealthSnapshot

        snap = HealthSnapshot(
            temperature_c=phone.battery_temp / 10.0,
            battery_level=phone.battery_level,
            healthy=True,
            thresholds=cfg.as_dict(),
        )
        return PreflightResult(
            ok=True,
            attempts=1,
            snapshot=snap,
            initial_snapshot=snap,
            thresholds=cfg.as_dict(),
        )
    prot_pkgs, prot_users = _journal_upload_protection(settings, journal=journal, exclude_job_id=job_id)
    res = preflight_health_check(
        phone,
        target_user=target_user,
        config=cfg,
        screen=screen,
        emit=emit_fn,
        sleep=(lambda _s: None) if is_fake else time.sleep,
        protected_packages=prot_pkgs,
        protected_users=prot_users,
    )
    if not res.ok:
        event: dict[str, object] = {
            "t": "needs",
            "kind": "human",
            "scope": "phone",
            "stop_kind": "phone_unhealthy",
            "reason_code": "phone_unhealthy",
            "why": res.reason,
            "needs_owner": res.needs_owner,
            "reboot_suggested": res.reboot_suggested,
            "reboot_note": res.reboot_note,
            "thresholds": res.thresholds,
            "user": target_user,
        }
        if brand:
            event["brand"] = brand
        if platform:
            event["platform"] = platform
        if profile_id:
            event["profile_id"] = profile_id
        emit_fn(event)
        if journal is not None and job_id:
            try:
                journal.set_state(job_id, "needs_human")
            except Exception:  # noqa: BLE001
                pass
    return res


def cmd_health(args: argparse.Namespace, settings: Settings) -> int:
    """Read-only phone health preflight report (or opt-in robot-space self-heal with --heal)."""
    if getattr(args, "warmup", False):
        mode = "warmup"
    elif getattr(args, "account", False):
        mode = "account"
    else:
        mode = "post"
    phone, _ = build(args, settings, mode=mode, sync_wifi=False)
    try:
        is_fake = isinstance(phone, FakePhone)
        cfg = getattr(settings, "health", None) or HealthConfig()
        allow_heal = bool(getattr(args, "heal", False))
        prot_pkgs: set[str] = set()
        prot_users: set[int] = set()
        if allow_heal:
            prot_pkgs, prot_users = _journal_upload_protection(settings)
        res = preflight_health_check(
            phone,
            target_user=getattr(args, "user", None),
            config=cfg,
            emit=None,
            sleep=(lambda _s: None) if is_fake else time.sleep,
            protected_packages=prot_pkgs,
            protected_users=prot_users,
            allow_heal=allow_heal,
            readonly=not allow_heal,
        )
        if args.json:
            emit({"t": "health_preflight", **res.as_dict()})
        else:
            print(res.format_report())
        return EXIT_OK if res.ok else EXIT_NEEDS
    finally:
        phone_close = getattr(phone, "close", None)
        if callable(phone_close):
            try:
                phone_close()
            except Exception:  # noqa: BLE001
                pass


def cmd_doctor(args: argparse.Namespace, settings: Settings) -> int:
    mode = "warmup" if getattr(args, "warmup", False) else "post"
    phone, _ = build(args, settings, mode=mode)
    apps = doctor.OWNER_APPS if args.owner else doctor.SPACE_APPS
    report = doctor.check(phone, apps, mode=mode, health_config=getattr(settings, "health", None))
    if mode == "warmup" and (report.health or {}).get("system_anr_focus"):
        # A frozen app ("Gmail isn't responding") stopped every session here (2026-12-28): tap Wait, check again.
        lock = PhoneLock(fallback=settings.data_dir / "phone.lock")
        try:
            lock.acquire()
        except LockHeld:
            log.info("doctor: a frozen-app window is open, but another job has the phone")
        else:
            try:
                leave_frozen_app(phone)
                report = doctor.check(phone, apps, mode=mode, health_config=getattr(settings, "health", None))
            finally:
                lock.release()
    if args.json:
        emit(report.as_dict())
    else:
        print(doctor.format_report(report))
    return EXIT_OK if report.ok else EXIT_ERROR


def cmd_window(args: argparse.Namespace, settings: Settings) -> int:
    if getattr(args, "warmup", False):
        body = {
            "now": datetime.now().isoformat(timespec="seconds"),
            "mode": "warmup",
            "inside": in_warmup_window(),
            "describe": describe_warmup(),
            "seconds_left": round(warmup_seconds_left()),
        }
    else:
        body = {
            "now": datetime.now().isoformat(timespec="seconds"),
            "mode": "post",
            "inside": in_window(),
            "describe": describe(),
            "seconds_left": round(seconds_left()),
        }
    emit(body) if args.json else print(f"{body['now']}  {body['describe']}")
    return EXIT_OK


def cmd_connect(args: argparse.Namespace, settings: Settings) -> int:
    """Find the phone again: the configured serial, mDNS (Wireless debugging), then the cable.

    Transport only (adb connect / mdns), never a shell command, so it is safe to run at 05:50:
    it wakes no app and changes nothing on the phone.
    """
    from .reconnect import Reconnector

    reconnector = Reconnector(
        settings.adb,
        cache_path=settings.data_dir / "transports.json",
        lan_scan=True,
    )
    pool = reconnector.discover_transports(settings.serial, usb_serial=settings.usb_serial)
    serial = reconnector.reconnect(
        settings.serial,
        cable_fallback=not args.no_cable,
        usb_serial=settings.usb_serial,
        known=pool,
    )
    if serial:
        if serial not in pool:
            pool.insert(0, serial)
        reconnector.remember([serial])
        emit({"t": "connected", "serial": serial, "state": reconnector.state_of(serial), "transports": pool})
        if args.json:
            pass
        else:
            print(f"connected: {serial}")
        return EXIT_OK
    services = reconnector.mdns_services()
    emit({"t": "offline", "configured": settings.serial, "transports": pool, "mdns": [vars(s) for s in services]})
    print("the phone is not reachable; plug the USB cable in and run this again")
    return EXIT_ERROR


def cmd_lock(args: argparse.Namespace, settings: Settings) -> int:
    holder = getattr(args, "holder", "robotapp") or "robotapp"
    lock = PhoneLock(holder=holder, fallback=settings.data_dir / "phone.lock", pid=0)
    if args.action == "status":
        info = lock.read()
        if info is None or lock.is_stale(info):
            print("free")
        else:
            print(f"held by {info.holder} (pid {info.pid}) since {info.since} until {info.until}")
        return EXIT_OK
    if args.action == "take":
        try:
            info = lock.acquire(wait_s=args.wait)
        except LockHeld as exc:
            log.error("%s", exc)
            emit({"t": "error", "reason_code": "lock_held", "reason": str(exc)})
            return EXIT_LOCKED
        print(f"taken until {info.until}")
        return EXIT_OK
    print("released" if lock.release() else "not ours to release")
    return EXIT_OK


def cmd_provision(args: argparse.Namespace, settings: Settings) -> int:
    """ section 4.1 / section 4.2: clean the phone, create one US space, put the apps and the VPN in, check for leaks."""
    phone, _ = build(args, settings)
    spaces = Spaces(phone)
    chameleon = Chameleon(settings.chameleon_url, settings.chameleon_token)

    emit({"t": "step", "name": "clean"})
    if args.clean:
        for package in ("com.rise.automatic.autoclicker.clicker",):
            try:
                phone.uninstall_for_user(package, 0)
                emit({"t": "info", "name": "uninstalled", "package": package})
            except Exception as exc:  # noqa: BLE001
                emit({"t": "info", "name": "not installed", "package": package, "detail": str(exc)})
        for user_id in args.delete_users:
            if user_id == 0:
                continue
            try:
                emit({"t": "info", "name": "user removed", "user": user_id, "detail": spaces.delete(user_id)})
            except Exception as exc:  # noqa: BLE001
                emit({"t": "info", "name": "user not removed", "user": user_id, "detail": str(exc)})
        timezone.disable_auto_detection(phone)

    if args.sfa_apk:
        emit({"t": "step", "name": "install sing-box"})
        sfa = Path(args.sfa_apk)
        if args.sfa_sha256:
            emit({"t": "info", "name": "apk certificate", "sha256": verify_apk(sfa, args.sfa_sha256)})
        install_apk(phone, sfa)

    if args.musically_apk:
        emit({"t": "step", "name": "install musically"})
        apk_path = Path(args.musically_apk)
        digest = verify_apk(apk_path, args.apk_sha256 or "")
        emit({"t": "info", "name": "apk certificate", "sha256": digest})
        if apk_path.suffix.lower() in (".apkm", ".xapk"):
            install_bundle(phone, apk_path, settings.data_dir / "tmp" / "apkm")
        else:
            install_apk(phone, apk_path)

    emit({"t": "step", "name": "create space"})
    existing = next((u for u in phone.users() if u.name == args.space_name), None)
    if existing is not None:
        # A re-run must not create a second space with the same name: reuse it and refresh what it holds.
        emit({"t": "info", "name": "space exists", "user": existing.id, "name": existing.name})
        space_user = existing.id
        spaces.start(space_user)
        spaces.configure(space_user)
        for package in SPACE_PACKAGES:
            try:
                phone.install_existing(package, space_user)
            except Exception as exc:  # noqa: BLE001
                log.warning("could not install %s into user %s: %s", package, space_user, exc)
        spaces.grant_media(space_user)
    else:
        created = spaces.create(args.space_name)
        space_user = created.user_id
        emit({"t": "info", "name": "space created", "user": space_user, "name": created.name})
    enter_space(phone, space_user)
    try:
        if args.proxy_id:
            screen = screen_for(phone, settings)
            if setup_vpn(phone, screen, chameleon, settings, space_user, args.proxy_id, emit).get("up"):
                bind_proxy(settings, space_user, args.proxy_id)
        else:
            screen = None

        if args.zone:
            emit({"t": "step", "name": "time zone"})
            emit({"t": "info", "name": "time zone", "zone": timezone.set_zone(phone, args.zone)})

        emit({"t": "step", "name": "leak check"})
        screen = screen or screen_for(phone, settings)
        from .leakcheck import check_us
        result = check_us(phone, screen, space_user, expected_ip=args.expected_ip, shots_dir=settings.shots_dir)
        emit({"t": "leakcheck", **result.as_dict()})
        emit({"t": "info", "name": "space ready", "user": space_user, "ok": result.ok})
        return EXIT_OK if result.ok else EXIT_ERROR
    finally:
        _cleanup_space(phone, screen=locals().get("screen"), restore_tz=bool(args.zone), allow_relink_past_limit=True)


def setup_vpn(
    phone, screen, chameleon, settings, user: int, proxy_id: str, emit, wait_s: float = 90.0, protocol: str | None = None
) -> dict:
    """Write the sing-box profile from Chameleon's proxy, get it onto the phone, lock the space to it.

    Order matters: lockdown off first (it would block the download), then the import, then wait for the tunnel,
    then always-on + lockdown. Returns the VPN state the phone reports.
    """
    from .vpn import SFA_PACKAGE, always_on, clear_lockdown, reset_sfa, serve_once, sfa_import, vpn_state

    emit({"t": "step", "name": "vpn"})
    proxy_body = chameleon.proxy(proxy_id)
    proxy = Proxy(
        host=str(proxy_body.get("host")),
        port=int(proxy_body.get("port") or 0),
        username=str(proxy_body.get("username") or ""),
        password=proxy_body.get("password"),
        protocol=str(protocol or proxy_body.get("protocol") or "socks5"),
    )
    def _serve_and_import(config: dict) -> tuple[bool, str | None]:
        live_serial = str(getattr(phone, "serial", "") or "")
        phone_host = live_serial.split(":")[0] if ":" in live_serial else settings.serial.split(":")[0]
        with serve_once(config, phone_host=phone_host) as (url, served):
            port = int(url.split("://", 1)[1].split("/", 1)[0].rsplit(":", 1)[1])
            path = "/" + url.split("://", 1)[1].split("/", 1)[1]
            import_url = url
            try:
                phone.reverse_port(port, port)
                import_url = f"http://127.0.0.1:{port}{path}"
            except Exception:  # noqa: BLE001 - a phone without reverse falls back to the LAN address
                pass
            try:
                sfa_import(phone, screen, import_url, user, emit)
            except Exception as exc:  # noqa: BLE001 - catch transport/runtime import failures, propagate fatal guards & bugs
                from .adb import _is_fatal_adb_guard

                if _is_fatal_adb_guard(exc):
                    raise
                if isinstance(exc, (RuntimeError, OSError, subprocess.SubprocessError)):
                    return False, f"{type(exc).__name__}: {exc}"
                mod = (getattr(type(exc), "__module__", "") or "").lower()
                if mod.startswith(("uiautomator2", "adbutils", "http.client", "urllib3", "requests")):
                    return False, f"{type(exc).__name__}: {exc}"
                raise
            for _ in range(20):
                if served["done"]:
                    break
                time.sleep(1.0)
            emit({"t": "info", "name": "profile import", "fetched": served["done"], "url_host": import_url.split("/")[2]})
            if not served["done"]:
                log.warning("setup_vpn: the phone did not fetch the SFA profile on user %d", user)
                return False, "the phone did not fetch the profile (SFA would not open the link?)"
        return True, None

    if phone is not None:
        _wake_screen(phone)
    clear_lockdown(phone, user)
    locked_up = False
    try:
        reset_sfa(phone, user)
        use_failover = not protocol
        ok, reason = _serve_and_import(build_config(proxy, failover=use_failover))
        if not ok and use_failover:
            emit({"t": "warning", "name": "vpn failover config failed, falling back to single protocol", "reason": reason})
            reset_sfa(phone, user)
            ok, reason = _serve_and_import(build_config(proxy, failover=False))
        if not ok:
            emit({"t": "error", "reason": reason or "profile import failed"})
            return {"up": False, "reason": reason or "profile import failed"}

        time.sleep(2.0)
        phone.force_stop(SFA_PACKAGE, user)
        time.sleep(1.0)
        phone.start_app(SFA_PACKAGE, user)
        time.sleep(2.0)

        state: dict = {}
        for i in range(int(wait_s)):
            state = vpn_state(phone, user)
            if state["up"]:
                break
            if screen is not None and i >= 2 and i % 5 == 2:
                _tap_start_if_present(screen, emit, phone=phone, user=user)
            time.sleep(1.0)
        if not state.get("up"):
            emit({"t": "info", "name": "vpn not up", "detail": state.get("detail")})
            log.warning("setup_vpn: the VPN did not come up on user %d after %ss: %s", user, wait_s, state.get("detail"))
            return state
        always_on(phone, user)
        locked_up = True
        state = vpn_state(phone, user)
        emit({"t": "info", "name": "vpn locked", **{k: state[k] for k in ("up", "always_on_app", "lockdown")}})
        return state
    finally:
        # 2026-12-10: fail-closed! Never leave a US space with lockdown=false after an aborted rebuild.
        if not locked_up and user != 0 and phone is not None:
            try:
                with _phone_cleanup(phone):
                    always_on(phone, user)
                log.warning("setup_vpn: restored fail-closed always-on lockdown on user %d after incomplete rebuild", user)
            except Exception:  # noqa: BLE001 - best effort; never mask original error
                pass


def _tap_start_if_present(screen, emit, *, phone=None, user: int | None = None, deadline: float | None = None) -> None:
    """SFA's big button is the only tap the robot needs on this app; names differ between versions."""
    from xml.etree.ElementTree import ParseError

    from .ui import find_exact, parse_hierarchy_xml
    from .vpn import SFA_PACKAGE

    start_labels = ("Start", "Enable", "Connect", "Turn on", "Start service")
    if deadline is not None and isinstance(phone, AdbPhone):
        from .vpn import recovery_foreground

        _sfa_dialog_pkgs = ("vpndialogs", "permissioncontroller", "hoffnung", "packageinstaller")

        def _is_sfa_or_dialog_fore() -> tuple[bool, bool]:
            rem = deadline - time.monotonic()
            if rem <= 0:
                return False, False
            fore = recovery_foreground(phone, min(2.5, rem))
            if fore == (SFA_PACKAGE, user):
                return True, False
            pkg = (fore[0] if isinstance(fore, tuple) and fore else "").lower()
            if pkg == "android" or any(tok in pkg for tok in _sfa_dialog_pkgs):
                return True, True
            return False, False

        def _read_recovery_elements() -> list:
            if screen is not None and callable(getattr(screen, "elements", None)):
                try:
                    elements = list(screen.elements())
                    if elements:
                        return elements
                except Exception as exc:  # noqa: BLE001 - fall back to raw uiautomator dump
                    from .adb import _is_fatal_adb_guard

                    if _is_fatal_adb_guard(exc):
                        raise
            rem = min(3.0, deadline - time.monotonic())
            if rem <= 0:
                return []
            uid_tag = int(user) if user is not None else 0
            path = f"/data/local/tmp/robotapp-vpn-{uid_tag}.xml"
            xml = phone.shell(
                f"rm -f {path}; uiautomator dump {path} >/dev/null && cat {path}; rm -f {path}",
                timeout=max(1.0, rem),
            )
            try:
                return parse_hierarchy_xml(xml)
            except ParseError:
                return []

        def _direct_tap(btn, label_note: str) -> None:
            rem = deadline - time.monotonic()
            if rem <= 0 or not btn.area:
                return
            x, y = btn.center
            phone.shell(f"input tap {x} {y}", timeout=max(1.5, min(2.5, rem)))
            emit({"t": "info", "name": "tapped", "label": label_note})

        ok_fore, _ = _is_sfa_or_dialog_fore()
        if not ok_fore:
            return
        for attempt in range(3):
            elements = _read_recovery_elements()
            if not elements:
                if attempt < 2 and deadline - time.monotonic() > 1.0:
                    time.sleep(0.4)
                    continue
                return
            low_text = " ".join((e.text or "") + " " + (e.desc or "") for e in elements).lower()
            if "overlay on the lock screen" in low_text or "display an overlay" in low_text or "requests to display an overlay" in low_text:
                for lbl in ("DENIED", "Deny", "Don't allow", "Cancel", "ALLOW", "Allow"):
                    btn = find_exact(elements, lbl)
                    if btn is not None and btn.enabled and btn.area:
                        _direct_tap(btn, f"{lbl} (overlay dialog)")
                        time.sleep(0.4)
                        break
                continue
            if "connection request" in low_text or "wants to set up a vpn" in low_text:
                ok_btn = find_exact(elements, "OK")
                if ok_btn is not None and ok_btn.enabled and ok_btn.area:
                    _direct_tap(ok_btn, "OK (VPN permission)")
                    time.sleep(0.4)
                    continue
            if "are you sure to import" in low_text:
                cancel_btn = find_exact(elements, "Cancel")
                if cancel_btn is not None and cancel_btn.enabled and cancel_btn.area:
                    _direct_tap(cancel_btn, "Cancel (stale import)")
                    time.sleep(0.4)
                    continue
            if find_exact(elements, "Started") is not None:
                return
            dismissed_prompt = False
            for lbl in ("No, thanks", "Allow"):
                prompt_btn = find_exact(elements, lbl)
                if prompt_btn is not None and prompt_btn.enabled and prompt_btn.area:
                    _direct_tap(prompt_btn, lbl)
                    time.sleep(0.4)
                    dismissed_prompt = True
                    break
            if dismissed_prompt:
                continue
            for label in start_labels:
                button = find_exact(elements, label)
                if button is None or not button.enabled or not button.area:
                    continue
                ok_now, is_dialog = _is_sfa_or_dialog_fore()
                if not ok_now or is_dialog:
                    return
                _direct_tap(button, label)
                return
            dash = find_exact(elements, "Dashboard")
            if dash is not None and dash.enabled and dash.area and attempt < 2 and deadline - time.monotonic() > 1.0:
                _direct_tap(dash, "Dashboard")
                time.sleep(0.5)
                continue
            if attempt < 2 and deadline - time.monotonic() > 1.2:
                time.sleep(0.4)
                ok_now, _ = _is_sfa_or_dialog_fore()
                if not ok_now:
                    return
        return

    elements = screen.elements()
    text = " ".join((e.text or "") + " " + (e.desc or "") for e in elements).lower()
    if "overlay on the lock screen" in text or "display an overlay" in text or "requests to display an overlay" in text:
        target_phone = phone if phone is not None else getattr(screen, "phone", None)
        for label in ("DENIED", "Deny", "Don't allow", "Cancel", "ALLOW", "Allow"):
            btn = find_exact(elements, label)
            if btn is not None:
                if target_phone is not None and btn.bounds != (0, 0, 0, 0):
                    cx, cy = btn.center
                    target_phone.shell(f"input tap {cx} {cy}", timeout=10)
                else:
                    screen.tap(btn)
                emit({"t": "info", "name": "tapped", "label": f"{label} (overlay dialog)"})
                return
        return
    if "are you sure to import" in text:
        cancel = find_exact(elements, "Cancel")
        if cancel is not None:
            screen.tap(cancel)
            emit({"t": "info", "name": "tapped", "label": "Cancel (stale import)"})
            return
    if "connection request" in text or "wants to set up a vpn" in text:
        ok = find_exact(elements, "OK")
        if ok is not None:
            screen.tap(ok)
            emit({"t": "info", "name": "tapped", "label": "OK (VPN permission)"})
            return
    if find_exact(elements, "Started") is not None:
        return
    for label in ("No, thanks", "Allow"):
        prompt_btn = find_exact(elements, label)
        if prompt_btn is not None:
            screen.tap(prompt_btn)
            emit({"t": "info", "name": "tapped", "label": label})
            return
    for label in start_labels:
        button = find_exact(elements, label)
        if button is not None:
            screen.tap(button)
            emit({"t": "info", "name": "tapped", "label": label})
            return
    dash = find_exact(elements, "Dashboard")
    if dash is not None:
        screen.tap(dash)
        emit({"t": "info", "name": "tapped", "label": "Dashboard"})
        return
    if phone is not None and user is not None:
        try:
            raw_fore = phone.fore_app()
            fore = (raw_fore[0] if isinstance(raw_fore, tuple) else (raw_fore or "")).lower()
        except Exception:  # noqa: BLE001
            fore = ""
        if fore and SFA_PACKAGE not in fore and not any(
            k in fore for k in ("vpndialogs", "permissioncontroller", "hoffnung", "packageinstaller")
        ):
            try:
                phone.start_app(SFA_PACKAGE, user)
                emit({"t": "info", "name": "refocused", "package": SFA_PACKAGE, "from": fore})
            except Exception:  # noqa: BLE001
                pass


def cmd_vpn(args: argparse.Namespace, settings: Settings) -> int:
    """(Re)build the VPN for one space: clear lockdown, import the profile, wait, then lock it down."""
    phone, _ = build(args, settings)
    _wake_screen(phone)
    enter_space(phone, args.user)
    try:
        _wake_screen(phone)
        screen = screen_for(phone, settings)
        chameleon = Chameleon(settings.chameleon_url, settings.chameleon_token)
        state = setup_vpn(
            phone,
            screen,
            chameleon,
            settings,
            args.user,
            args.proxy_id,
            emit,
            protocol=getattr(args, "protocol", None) or None,
        )
        if state.get("up"):
            bind_proxy(settings, args.user, args.proxy_id)
    finally:
        _cleanup_space(phone)
    emit({"t": "vpn", **state})
    return EXIT_OK if state.get("up") else EXIT_ERROR


def vpn_check(phone, user: int, wait_s: float = 30.0, sleep=time.sleep) -> dict:
    """Is the space's VPN up, always-on and locked down? Never switches the screen (pre-flight, 05:45).

    Android stops a space in the background, and a stopped space has no tunnel at all; so the space
    is started in the background first (`am start-user`), then the always-on VPN gets ``wait_s`` to
    come up by itself. Nothing is rebuilt here: that needs the space in front (`robot vpn`).
    """
    from .vpn import SFA_PACKAGE, vpn_state

    try:
        phone.start_user(user)
    except Exception as exc:  # noqa: BLE001 - a space that cannot start shows as "down" below
        log.warning("vpn check: could not start user %s: %s", user, exc)
    waited = 0.0
    while True:
        state = vpn_state(phone, user)
        ready = bool(state.get("up") and state.get("lockdown") and state.get("always_on_app") == SFA_PACKAGE)
        if ready or waited >= wait_s:
            return {"user": user, "ready": ready, **state}
        sleep(3.0)
        waited += 3.0


def cmd_vpn_check(args: argparse.Namespace, settings: Settings) -> int:
    phone, _ = build(args, settings)
    state = vpn_check(phone, args.user, wait_s=args.wait)
    emit({"t": "vpn_check", **state})
    return EXIT_OK if state["ready"] else EXIT_ERROR


def cmd_zone(args: argparse.Namespace, settings: Settings) -> int:
    phone, _ = build(args, settings)
    # Going to New York freezes G2G's apps first, so they never see the jump (PLAN Ãƒâ€šÃ‚Â§4.6).
    zone = timezone.to_us(phone) if args.zone == "newyork" else timezone.to_jakarta(phone)
    emit({"t": "info", "name": "time zone", "zone": zone})
    return EXIT_OK


def cmd_leak(args: argparse.Namespace, settings: Settings) -> int:
    """The leak check on its own: VPN up and locked, the exit in the US, the right zone, no SIM."""
    from .leakcheck import check_g2g, check_us
    from .vpn import always_on

    phone, _ = build(args, settings)
    enter_space(phone, args.user)
    screen = None
    try:
        screen = screen_for(phone, settings)
        if args.user == 0:
            result = check_g2g(phone, screen, settings.shots_dir)
        else:
            if not args.no_lock:
                state = always_on(phone, args.user)
                emit({"t": "info", "name": "always-on", **state})
            _ensure_vpn_up(phone, screen, args.user, emit)
            result = check_us(phone, screen, args.user, expected_ip=args.expected_ip or None, shots_dir=settings.shots_dir)
    finally:
        _cleanup_space(phone, screen=screen, restore_tz=False, allow_relink_past_limit=True)
    emit({"t": "leakcheck", **result.as_dict()})
    return EXIT_OK if result.ok else EXIT_ERROR


def cmd_brands(args: argparse.Namespace, settings: Settings) -> int:
    """The robot's own registry: which brand lives in which space (PLAN section 7.1)."""
    from .registry import Registry

    registry = Registry(settings.db_path)
    try:
        if args.action == "add":
            raw_text = Path(args.file).read_text(encoding="utf-8-sig") if args.file else sys.stdin.read().lstrip("\ufeff")
            body = json.loads(raw_text)
            brand = registry.add_brand(
                str(body["brand_id"]), str(body.get("name") or body["brand_id"]),
                body.get("network") or {"home": "ID"}, body.get("accounts") or [],
            )
            emit({"t": "brand", "brand_id": brand.brand_id, "name": brand.name, "state": brand.state,
                  "space_user": brand.space_user})
            return EXIT_OK
        for brand in registry.brands():
            emit({"t": "brand", "brand_id": brand.brand_id, "name": brand.name, "state": brand.state,
                  "space_user": brand.space_user, "home": brand.home})
        return EXIT_OK
    finally:
        registry.close()


def cmd_setup_next(args: argparse.Namespace, settings: Settings) -> int:
    """Wait nothing: the next waiting brand gets the next free space, then setup and login run.

    Step 9's piece: the registry decides who goes next; the space work itself is `provision`
    (one space) plus `login` (one account), which this command calls in order.
    """
    from .registry import Registry

    registry = Registry(settings.db_path)
    try:
        brand = registry.next_waiting()
        if brand is None:
            emit({"t": "info", "name": "nothing waiting"})
            return EXIT_OK
        emit({"t": "step", "name": "setup-next", "brand": brand.brand_id})
        phone, _ = build(args, settings)
        busy_users = {s["user_id"] for s in registry.spaces() if s.get("brand_id")}
        spare = [u for u in phone.users() if not u.owner and u.id not in busy_users]
        if spare:
            space_user = spare[0].id
            registry.assign(brand.brand_id, space_user, spare[0].name)
        elif registry.free_slots(phone.max_users()) > 0:
            space = Spaces(phone).create(args.space_name or f"space {brand.name[:12]}")
            space_user = space.user_id
            registry.assign(brand.brand_id, space_user, space.name)
        else:
            emit({"t": "info", "name": "no free space", "brand": brand.brand_id})
            return EXIT_ERROR
        emit({"t": "info", "name": "assigned", "brand": brand.brand_id, "user": space_user})
        return EXIT_OK
    finally:
        registry.close()


def cmd_release(args: argparse.Namespace, settings: Settings) -> int:
    """A brand leaves the phone: log out is the user's, the wipe is the robot's (PLAN section 4.8)."""
    from .registry import Registry

    registry = Registry(settings.db_path)
    try:
        user_id = registry.release(args.brand)
        if user_id is None:
            emit({"t": "error", "reason": "no such brand, or it has no space"})
            return EXIT_ERROR
        emit({"t": "step", "name": "wipe", "user": user_id})
        phone, _ = build(args, settings)
        spaces = Spaces(phone)
        if not args.no_wipe:
            spaces.wipe(user_id)      # stop, then remove the user: new Android IDs for the next brand
            registry.space_wiped(user_id)
        emit({"t": "info", "name": "released", "brand": args.brand, "user": user_id, "wiped": not args.no_wipe})
        return EXIT_OK
    finally:
        registry.close()


def _lookup_registry_account_record(
    db_path: Path,
    *,
    platform: str,
    email: str = "",
    profile_id: str = "",
) -> dict | None:
    """Best-effort read of a brand's saved account record (e.g. ``email_type='google-signin'``)."""
    if not db_path.is_file():
        return None
    from .registry import Registry

    reg = Registry(db_path)
    try:
        return reg.find_account_record(platform=platform, email=email, profile_id=profile_id)
    except sqlite3.Error:
        return None
    finally:
        reg.close()


def _lookup_chameleon_email_item(chameleon: Chameleon | None, email: str) -> dict | None:
    if chameleon is None or not email or not hasattr(chameleon, "email_account_by_address"):
        return None
    try:
        return chameleon.email_account_by_address(email)
    except Exception:  # noqa: BLE001
        return None


def cmd_login(args: argparse.Namespace, settings: Settings) -> int:
    from . import login_policy

    phone, _ = build(args, settings)
    screen = screen_for(phone, settings)
    chameleon = Chameleon(settings.chameleon_url, settings.chameleon_token)
    journal = Journal(settings.db_path)
    job_id = args.job or f"login-{uuid.uuid4().hex[:8]}"

    try:
        requested_method = normalize_auth_method(getattr(args, "method", "auto"))
    except RobotError as exc:
        emit({"t": "error", "reason": str(exc)})
        return EXIT_ERROR
    if args.platform == "instagram" and requested_method == "google":
        emit({"t": "error", "reason": "Instagram does not support Google sign-in (Facebook/email/phone only); use --method email"})
        return EXIT_ERROR

    # The login name comes from Chameleon (the email assigned to the profile) unless given.
    # Look it up before entering the space so a Chameleon error never strands the phone in a secondary space.
    email = args.email
    looked_up_email, account_id = chameleon.login_identity(args.profile_id, args.platform)
    if not email:
        email = looked_up_email
        if not email:
            journal.start_job(job_id, "login", payload={"platform": args.platform, "user": args.user, "profile": args.profile_id})
            emit({"t": "error", "reason": "no email assigned to this profile in Chameleon: pass --email, "
                                          "or link the account on the brand page"})
            journal.set_state(job_id, "failed")
            return EXIT_ERROR
        emit({"t": "info", "name": "login name", "email": email})
        args.email = email
    if args.platform == "youtube" and is_devloop_email(email):
        journal.start_job(job_id, "login", payload={"platform": args.platform, "user": args.user, "profile": args.profile_id})
        emit({"t": "error", "reason": "YouTube login requires a Google/Gmail account, not @devloop.store"})
        journal.set_state(job_id, "failed")
        return EXIT_ERROR
    if args.platform == "youtube" and not account_id:
        journal.start_job(job_id, "login", payload={"platform": args.platform, "user": args.user, "profile": args.profile_id})
        emit({"t": "error", "reason": "no Gmail account assigned to this YouTube profile in Chameleon"})
        journal.set_state(job_id, "failed")
        return EXIT_ERROR

    tiktok_method = "email"
    if args.platform == "tiktok":
        acct_rec = (
            _lookup_registry_account_record(settings.db_path, platform="tiktok", email=email, profile_id=args.profile_id)
            if requested_method == "auto"
            else None
        )
        cham_item = _lookup_chameleon_email_item(chameleon, email) if requested_method == "auto" else None
        tiktok_method = resolve_tiktok_auth_method(
            requested_method,
            email=email,
            account_record=acct_rec,
            chameleon_email_item=cham_item,
            profile_id=args.profile_id,
        )
        if tiktok_method == "google" and is_devloop_email(email):
            journal.start_job(job_id, "login", payload={"platform": args.platform, "user": args.user, "profile": args.profile_id})
            emit({"t": "error", "reason": "TikTok Google sign-in requires a Google/Gmail account, not @devloop.store"})
            journal.set_state(job_id, "failed")
            return EXIT_ERROR
        if tiktok_method == "google":
            try:
                require_google_account_in_space(phone, args.user, email)
            except NeedsHuman as exc:
                emit(exc.as_event())
                return EXIT_NEEDS
            except RobotError as exc:
                emit({"t": "error", "reason": str(exc)})
                return EXIT_ERROR

    device_id = login_policy.phone_device_id(phone)
    try:
        login_policy.check_login_allowed(
            journal,
            platform=args.platform,
            user=args.user,
            profile_id=args.profile_id,
            email=email,
            device_id=device_id,
            allow_relogin=bool(getattr(args, "force", False)),
        )
    except NeedsHuman as exc:
        emit(exc.as_event())
        return EXIT_NEEDS

    journal.start_job(
        job_id,
        "login",
        payload={
            "platform": args.platform,
            "user": args.user,
            "profile": args.profile_id,
            "email": email,
            "device_id": device_id,
        },
    )

    preflight = _run_preflight_health(
        phone,
        settings,
        target_user=args.user,
        emit_fn=emit,
        screen=screen,
        journal=journal,
        job_id=job_id,
        platform=args.platform,
        profile_id=args.profile_id,
        is_fake=isinstance(phone, FakePhone),
    )
    if not preflight.ok:
        _close_preflight_resources(phone=phone, screen=screen, journal=journal)
        return EXIT_NEEDS

    enter_space(phone, args.user)
    leave = True
    try:
        with attach_in_run_health_guard(
            phone,
            screen,
            target_user=args.user,
            config=getattr(settings, "health", None),
            emit=emit,
            sleep=(lambda _s: None) if isinstance(phone, FakePhone) else time.sleep,
        ):
            if is_devloop_email(email):
                DevloopCodeReader.snapshot_existing(phone, app=args.platform, email=email)

            def code_provider() -> str:
                if args.code:
                    return args.code
                if args.code_file:
                    # A manual run in the background: the code arrives after TikTok has sent it, so the
                    # robot polls a file - the person writes the code into it when they read the email.
                    path = Path(args.code_file)
                    emit({"t": "needs", "kind": "email_code", "platform": args.platform,
                          "note": f"type the 6-digit code into {path}; the robot waits (5 min)"})
                    deadline = time.monotonic() + 300
                    while time.monotonic() < deadline:
                        try:
                            if path.is_file():
                                value = path.read_text(encoding="utf-8").strip()
                                if value:
                                    return value
                        except OSError:
                            pass
                        time.sleep(5.0)
                    print("the code file never appeared; giving up", file=sys.stderr, flush=True)
                    return ""
                if is_devloop_email(email):
                    return DevloopCodeReader.poll_fresh_code(
                        phone,
                        user=args.user,
                        email=email,
                        app=args.platform,
                        existing=set(),
                        wait_s=75.0,
                        emit=emit,
                    )
                elif not sys.stdin.isatty():
                    return _poll_gmail_notification_code(phone, emit)
                emit({"t": "needs", "kind": "email_code", "platform": args.platform})
                print("Type the 6-digit code from the account's email and press Enter:", file=sys.stderr, flush=True)
                return sys.stdin.readline().strip()

            if args.platform == "youtube":
                # The Google sign-in (PLAN section 5.6): the brand's Gmail goes into the space's settings,
                # and YouTube's avatar is checked to be the brand's channel. The email and its account id
                # were looked up above, the same way as the other platforms.
                from .login.google import GoogleLogin

                login = GoogleLogin(
                    phone, screen, chameleon, emit=emit, shots_dir=settings.shots_dir, code_provider=code_provider
                )
            elif args.platform == "tiktok":
                from .login.tiktok import TikTokLogin

                if not args.package:
                    args.package = tiktok_package(args.user)     # trill for G2G's owner user, musically in a space
                login = TikTokLogin(
                    phone, screen, chameleon, emit=emit, shots_dir=settings.shots_dir, code_provider=code_provider,
                    user=args.user,
                )
            else:
                from .login.instagram import InstagramLogin
                from .post.instagram import INSTAGRAM as INSTAGRAM_PACKAGE

                if not args.package:
                    args.package = INSTAGRAM_PACKAGE
                login = InstagramLogin(
                    phone, screen, chameleon, emit=emit, shots_dir=settings.shots_dir, code_provider=code_provider,
                    user=args.user,
                )
            try:
                if args.user > 0:
                    _ensure_vpn_up(phone, screen, args.user, emit)
                if args.platform == "youtube":
                    result = login.login(args.email, account_id, args.user)
                elif args.platform == "tiktok" and tiktok_method == "google":
                    result = login.login(args.profile_id, args.email, args.package, method="google")
                else:
                    result = login.login(args.profile_id, args.email, args.package)
            except NeedsHuman as exc:
                if "captcha" in str(getattr(exc, "kind", "") or "").lower() or "captcha" in (exc.why or "").lower():
                    login_policy.record_captcha_stop(
                        journal,
                        job_id,
                        platform=args.platform,
                        user=args.user,
                        profile_id=args.profile_id,
                        why=exc.why,
                    )
                emit(exc.as_event())
                journal.set_state(job_id, "needs_human")
                if getattr(args, "keep_space", False):
                    leave = False
                return EXIT_NEEDS
            except NeedsCode as exc:
                emit(exc.as_event())
                journal.set_state(job_id, "needs_code")
                if getattr(args, "keep_space", False):
                    leave = False
                return EXIT_NEEDS
            except Exception as exc:
                # A flow that dies (a screen that never came, a phone that dropped) must not leave the job
                # "running": the next session reads that state to decide whether a login is already happening.
                journal.set_state(job_id, "failed")
                emit({"t": "error", "job": job_id, "reason": f"{type(exc).__name__}: {exc}"})
                raise
            if result.logged_in:
                login_policy.record_device_binding(
                    journal,
                    platform=args.platform,
                    device_id=device_id,
                    user=args.user,
                    profile_id=args.profile_id,
                    email=email,
                )
            journal.set_state(job_id, "done" if result.logged_in else "failed")
            handle = result.channel if args.platform == "youtube" else result.handle
            emit({"t": "done", "job": job_id, "handle": handle, "logged_in": result.logged_in})
            return EXIT_OK if result.logged_in else EXIT_ERROR
    finally:
        if leave:
            _cleanup_space(phone, screen=locals().get("screen"), restore_tz=False, allow_relink_past_limit=True)


_BLOCKED_PROFILE_ID = "a71775cde9e44208b00c71b2be00fdce"


def _cmd_account_make_alias(args: argparse.Namespace, settings: Settings) -> int:
    """Create a random unrelated @devloop.store alias, save it, and link it to a brand."""
    from .devloop_alias import create_and_link_alias
    from .registry import Registry
    from .warmup.plan import OFF_LIMITS_BRANDS

    platform_arg = str(getattr(args, "platform", "") or "").strip().lower()
    platforms = ("tiktok", "instagram") if platform_arg == "both" else (platform_arg,)
    brand_id = (getattr(args, "brand_id", "") or "").strip()
    brand_name = (getattr(args, "brand_name", "") or "").strip()
    no_chameleon = bool(getattr(args, "no_chameleon", False))
    single_pid = (getattr(args, "profile_id", "") or "").strip()
    tt_pid = (getattr(args, "tiktok_profile_id", "") or "").strip()
    ig_pid = (getattr(args, "instagram_profile_id", "") or "").strip()

    try:
        if brand_id:
            bid_low = brand_id.lower()
            if bid_low in OFF_LIMITS_BRANDS or any(bid_low == b[:8] for b in OFF_LIMITS_BRANDS):
                raise RobotError(f"refusing protected GTA 6 Clips brand {brand_id}")
            check_account_allowed(profile_id=brand_id)
        for pid in (single_pid, tt_pid, ig_pid):
            if pid:
                check_account_allowed(profile_id=pid)
    except RobotError as exc:
        emit({"t": "error", "reason": str(exc)})
        return EXIT_ERROR

    profile_ids: dict[str, str] = {}
    if single_pid and len(platforms) > 1:
        emit({"t": "error", "reason": "use --tiktok-profile-id and/or --instagram-profile-id with --platform both (not --profile-id)"})
        return EXIT_ERROR
    if single_pid and len(platforms) == 1:
        profile_ids[platforms[0]] = single_pid
    if tt_pid:
        profile_ids["tiktok"] = tt_pid
    if ig_pid:
        profile_ids["instagram"] = ig_pid

    if not no_chameleon and not settings.chameleon_token:
        emit({"t": "error", "reason": "CHAMELEON_TOKEN is not set in environment or .env (or pass --no-chameleon)"})
        return EXIT_ERROR

    chameleon = None if no_chameleon else Chameleon(settings.chameleon_url, settings.chameleon_token)
    registry = Registry(settings.db_path)
    try:
        if brand_id and registry.brand(brand_id) is None:
            emit({"t": "error", "reason": f"brand {brand_id} not found in RobotApp registry"})
            return EXIT_ERROR
        try:
            result = create_and_link_alias(
                chameleon=chameleon,
                registry=registry,
                brand_id=brand_id,
                brand_name=brand_name,
                platforms=platforms,
                profile_ids=profile_ids,
                handle=(getattr(args, "handle", "") or "").strip(),
                notes=(getattr(args, "notes", "") or "").strip(),
            )
        except RobotError as exc:
            emit({"t": "error", "reason": str(exc)})
            return EXIT_ERROR
        emit({"t": "alias", "ok": True, "registry_linked": bool(brand_id), **result})
        return EXIT_OK
    finally:
        registry.close()


def cmd_account(args: argparse.Namespace, settings: Settings) -> int:
    """Manage Google / YouTube / TikTok / Instagram accounts inside a secondary space."""
    action = args.account_action
    if action == "make-alias":
        return _cmd_account_make_alias(args, settings)
    app_arg = "google" if action == "google-add" else args.app
    profile_id = getattr(args, "profile_id", "") or ""
    email = (getattr(args, "email", "") or "").strip()
    if args.user <= 0:
        emit({"t": "error", "reason": f"refusing account {action} on owner user {args.user}; use a secondary space (--user 11)"})
        return EXIT_ERROR
    try:
        check_account_allowed(profile_id=profile_id, email=email)
    except RobotError as exc:
        emit({"t": "error", "reason": str(exc)})
        return EXIT_ERROR

    dry_run = bool(getattr(args, "dry_run", False))
    use_switch = action == "switch" or bool(getattr(args, "switch", False))
    expected_handle = (getattr(args, "expected_handle", "") or "").strip()
    use_fallback_phone = bool(getattr(args, "use_fallback_phone", False))
    ensure_gmail = bool(getattr(args, "ensure_gmail", True))
    password_env = getattr(args, "password_env", "ROBOT_TEST_PASSWORD")
    try:
        requested_method = normalize_auth_method(getattr(args, "method", "auto"))
    except RobotError as exc:
        emit({"t": "error", "reason": str(exc)})
        return EXIT_ERROR
    if app_arg == "instagram" and requested_method == "google":
        emit({"t": "error", "reason": "Instagram does not support Google sign-in (Facebook/email/phone only); use --method email"})
        return EXIT_ERROR
    target_apps = ("youtube", "tiktok", "instagram") if (action == "switch" and app_arg == "all") else (app_arg,)
    chameleon = Chameleon(settings.chameleon_url, settings.chameleon_token) if (profile_id or settings.chameleon_token) else None
    journal = Journal(settings.db_path)

    resolved_plan = []
    for t_app in target_apps:
        t_email = email
        t_acct_id = ""
        t_pid = profile_id
        if chameleon is not None and action in ("login", "signup", "google-add", "switch"):
            try:
                t_email, t_acct_id, t_pid = chameleon.resolve_account_from_chameleon(
                    email=t_email,
                    profile_id=t_pid,
                    platform=t_app,
                )
            except ChameleonError:
                if profile_id:
                    raise
        if action in ("login", "signup", "google-add", "switch") and not t_email:
            emit({"t": "error", "reason": "--email is required (or pass --profile-id with an assigned email)"})
            return EXIT_ERROR
        try:
            check_account_allowed(profile_id=t_pid, email=t_email)
        except RobotError as exc:
            emit({"t": "error", "reason": str(exc)})
            return EXIT_ERROR
        if t_app in ("youtube", "google") and is_devloop_email(t_email):
            emit({"t": "error", "reason": f"{t_app} requires a Google/Gmail account, not @devloop.store"})
            return EXIT_ERROR

        t_method = "email"
        if t_app == "tiktok" and action in ("login", "signup", "switch"):
            acct_rec = (
                _lookup_registry_account_record(settings.db_path, platform="tiktok", email=t_email, profile_id=t_pid)
                if requested_method == "auto"
                else None
            )
            cham_item = _lookup_chameleon_email_item(chameleon, t_email) if requested_method == "auto" else None
            t_method = resolve_tiktok_auth_method(
                requested_method,
                email=t_email,
                account_record=acct_rec,
                chameleon_email_item=cham_item,
                profile_id=t_pid,
            )
            if t_method == "google" and is_devloop_email(t_email):
                emit({"t": "error", "reason": "TikTok Google sign-in requires a Google/Gmail account, not @devloop.store"})
                return EXIT_ERROR
        elif t_app == "instagram" and requested_method == "google":
            emit({"t": "info", "name": "auth_method", "app": "instagram", "method": "email", "note": "Instagram has no Google sign-in; keeping email + code"})

        if action in ("login", "signup", "switch") and not dry_run:
            tries = journal.account_tries_today(t_app, args.user)
            if tries >= 3:
                emit(
                    {
                        "t": "error",
                        "reason_code": "daily_limit",
                        "app": t_app,
                        "user": args.user,
                        "tries": tries,
                        "reason": f"already reached {tries} live {t_app} attempts today in user {args.user}; stop for today",
                    }
                )
                return EXIT_ERROR
        t_secret = None
        if action in ("login", "signup", "google-add", "switch") and not (t_app == "tiktok" and t_method == "google"):
            t_secret = resolve_secret(
                chameleon,
                profile_id=t_pid,
                platform=t_app,
                account_id=t_acct_id,
                password_env=password_env,
            )
        resolved_plan.append((t_app, t_email, t_acct_id, t_pid, t_secret, t_method))

    phone, _ = build(args, settings, mode="account")
    base_job_id = (getattr(args, "job", "") or "").strip()

    def code_provider() -> str:
        explicit = (getattr(args, "code", "") or "").strip()
        if explicit:
            return explicit
        code_file = (getattr(args, "code_file", "") or "").strip()
        if code_file and not dry_run:
            path = Path(code_file)
            deadline = time.monotonic() + 300.0
            while time.monotonic() < deadline:
                try:
                    if path.is_file():
                        val = path.read_text(encoding="utf-8").strip()
                        if val:
                            return val
                except OSError:
                    pass
                time.sleep(3.0)
        return ""

    # Read-only pre-check for TikTok Google sign-in before waking screen, switching spaces, or launching apps.
    for t_app, t_email, _, _, _, t_method in resolved_plan:
        if t_app == "tiktok" and t_method == "google" and action in ("login", "signup", "switch"):
            try:
                require_google_account_in_space(phone, args.user, t_email)
            except NeedsHuman as exc:
                emit(exc.as_event())
                return EXIT_NEEDS
            except RobotError as exc:
                emit({"t": "error", "reason": str(exc)})
                return EXIT_ERROR

    capture_dir = (
        (REPO_ROOT / "tests" / "fixtures" / "accounts")
        if getattr(args, "capture_fixtures", False)
        else None
    )
    incidents_dir = settings.data_dir / "incidents"
    before_flow = True
    current_app = target_apps[0]
    current_job_id = ""
    prev_timeout: str | None = None
    preflight = _run_preflight_health(
        phone,
        settings,
        target_user=args.user,
        emit_fn=emit,
        journal=journal,
        platform=current_app,
        profile_id=profile_id,
        is_fake=isinstance(phone, FakePhone),
    )
    if not preflight.ok:
        _close_preflight_resources(phone=phone, journal=journal)
        return EXIT_NEEDS
    health_stack = ExitStack()
    health_guard = health_stack.enter_context(
        attach_in_run_health_guard(
            phone,
            None,
            target_user=args.user,
            config=getattr(settings, "health", None),
            emit=emit,
            sleep=(lambda _s: None) if isinstance(phone, FakePhone) else time.sleep,
        )
    )
    try:
        _wake_screen(phone)
        enter_space(phone, args.user)
        try:
            prev_timeout = wake_screen_stealth(phone, user_id=args.user, extend_timeout_ms=300000)
        except Exception:  # noqa: BLE001
            _wake_screen(phone)
        screen = screen_for(phone, settings)
        health_guard.attach_screen(screen)
        timezone.to_us(phone)
        _ensure_vpn_up(phone, screen, args.user, emit)
        if not isinstance(phone, FakePhone):
            st = vpn_state(phone, args.user)
            if not (st.get("up") and st.get("lockdown")):
                raise RobotError(f"user {args.user} VPN must be up with lockdown enabled before opening apps (got {st})")
        before_flow = False

        # Ensure matching Gmail account is signed into Space & Gmail Inbox when logging in/switching
        ensured_gmails: set[str] = set()
        if action in ("login", "switch") and not dry_run and ensure_gmail:
            from .login.google import GoogleLogin

            for t_app, t_email, t_acct_id, _, _, t_method in resolved_plan:
                if t_app == "tiktok" and t_method == "google":
                    continue  # Gmail for TikTok Google sign-in is added by hand; never auto-type Gmail password
                lower_em = t_email.lower()
                if is_devloop_email(lower_em) or not lower_em.endswith("@gmail.com") or lower_em in ensured_gmails:
                    continue
                ensured_gmails.add(lower_em)
                if not account_in_space(phone, args.user, t_email):
                    g_sec = resolve_gmail_secret(chameleon, account_id=t_acct_id, password_env=password_env)
                    if g_sec is not None:
                        emit({"t": "info", "name": "ensure_gmail", "user": args.user, "email": t_email})
                        g_flow = GoogleLogin(
                            phone,
                            screen,
                            chameleon,  # type: ignore[arg-type]
                            emit=emit,
                            shots_dir=settings.shots_dir,
                            code_provider=code_provider,
                        )
                        g_flow.add_account(
                            t_email,
                            g_sec,
                            args.user,
                            email_account_id=t_acct_id,
                            dry_run=False,
                            incidents_dir=incidents_dir,
                            job_id=base_job_id or f"acct-gmail-{uuid.uuid4().hex[:8]}",
                        )

        all_ok = True
        for t_app, t_email, t_acct_id, t_pid, t_secret, t_method in resolved_plan:
            current_app = t_app
            if len(resolved_plan) == 1:
                current_job_id = base_job_id or f"acct-{action}-{uuid.uuid4().hex[:8]}"
            else:
                current_job_id = f"{base_job_id}-{t_app}" if base_job_id else f"acct-{action}-{t_app}-{uuid.uuid4().hex[:8]}"
            job_kind = "account_login" if action in ("login", "switch") else f"account_{action.replace('-', '_')}"
            job_payload: dict[str, object] = {"platform": t_app, "user": args.user, "email": t_email, "dry_run": dry_run}
            if t_app == "tiktok":
                job_payload["method"] = t_method
            journal.start_job(
                current_job_id,
                job_kind,
                payload=job_payload,
            )

            if action == "google-add":
                from .login.google import GoogleLogin

                flow = GoogleLogin(
                    phone,
                    screen,
                    chameleon,  # type: ignore[arg-type]
                    emit=emit,
                    shots_dir=settings.shots_dir,
                    code_provider=code_provider,
                )
                res = flow.add_account(
                    t_email,
                    t_secret,
                    args.user,
                    email_account_id=t_acct_id,
                    dry_run=dry_run,
                    incidents_dir=incidents_dir,
                    job_id=current_job_id,
                )
            elif t_app == "youtube":
                from .login.youtube import YouTubeAccount

                yt = YouTubeAccount(
                    phone,
                    screen,
                    chameleon,
                    emit=emit,
                    shots_dir=settings.shots_dir,
                    incidents_dir=incidents_dir,
                    code_provider=code_provider,
                )
                if action == "logout":
                    res = yt.logout_account(args.user, email=t_email, dry_run=dry_run, job_id=current_job_id)
                elif action in ("login", "switch"):
                    res = yt.login_account(
                        t_email,
                        t_secret,
                        args.user,
                        email_account_id=t_acct_id,
                        dry_run=dry_run,
                        switch=use_switch,
                        job_id=current_job_id,
                    )
                else:
                    res = yt.signup_account(
                        t_email,
                        t_secret,
                        args.user,
                        email_account_id=t_acct_id,
                        dry_run=dry_run,
                        username=getattr(args, "username", ""),
                        display_name=getattr(args, "display_name", ""),
                        capture_dir=capture_dir,
                        job_id=current_job_id,
                    )
            elif t_app == "tiktok":
                from .login.tiktok import TikTokLogin

                pkg = getattr(args, "package", "") or tiktok_package(args.user)
                tt = TikTokLogin(
                    phone,
                    screen,
                    chameleon,
                    emit=emit,
                    shots_dir=settings.shots_dir,
                    code_provider=code_provider,
                    user=args.user,
                    incidents_dir=incidents_dir,
                )
                if action == "logout":
                    res = tt.logout_account(pkg, email=t_email, dry_run=dry_run, job_id=current_job_id)
                elif action in ("login", "switch"):
                    login_kwargs: dict[str, object] = {
                        "profile_id": t_pid,
                        "dry_run": dry_run,
                        "switch": use_switch,
                        "expected_handle": expected_handle,
                        "job_id": current_job_id,
                    }
                    if t_method == "google":
                        login_kwargs["method"] = "google"
                    res = tt.login_account(t_email, t_secret, pkg, **login_kwargs)
                else:
                    by, bm, bd = _resolve_signup_dob(args)
                    signup_kwargs: dict[str, object] = {
                        "profile_id": t_pid,
                        "dry_run": dry_run,
                        "username": getattr(args, "username", ""),
                        "display_name": getattr(args, "display_name", ""),
                        "birth_year": by,
                        "birth_month": bm,
                        "birth_day": bd,
                        "use_fallback_phone": use_fallback_phone,
                        "capture_dir": capture_dir,
                        "job_id": current_job_id,
                    }
                    if t_method == "google":
                        signup_kwargs["method"] = "google"
                    res = tt.signup_account(t_email, t_secret, pkg, **signup_kwargs)
            else:
                from .login.instagram import INSTAGRAM as INSTAGRAM_PACKAGE, InstagramLogin

                pkg = getattr(args, "package", "") or INSTAGRAM_PACKAGE
                ig = InstagramLogin(
                    phone,
                    screen,
                    chameleon,
                    emit=emit,
                    shots_dir=settings.shots_dir,
                    code_provider=code_provider,
                    user=args.user,
                    incidents_dir=incidents_dir,
                )
                if action == "logout":
                    res = ig.logout_account(pkg, email=t_email, dry_run=dry_run, job_id=current_job_id)
                elif action in ("login", "switch"):
                    res = ig.login_account(
                        t_email,
                        t_secret,
                        pkg,
                        profile_id=t_pid,
                        dry_run=dry_run,
                        switch=use_switch,
                        expected_handle=expected_handle,
                        job_id=current_job_id,
                    )
                else:
                    by, bm, bd = _resolve_signup_dob(args)
                    res = ig.signup_account(
                        t_email,
                        t_secret,
                        pkg,
                        profile_id=t_pid,
                        dry_run=dry_run,
                        username=getattr(args, "username", ""),
                        display_name=getattr(args, "display_name", ""),
                        birth_year=by,
                        birth_month=bm,
                        birth_day=bd,
                        capture_dir=capture_dir,
                        job_id=current_job_id,
                    )

            if res.stopped_on == "already_logged_in":
                journal.mark(current_job_id, ABORTED_BEFORE_SUBMIT, platform=t_app)
            journal.set_state(current_job_id, "done" if res.ok else "failed")
            emit(res.as_event(current_job_id))
            all_ok = all_ok and res.ok
        return EXIT_OK if all_ok else EXIT_ERROR
    except NeedsHuman as exc:
        if (before_flow or getattr(exc, "before_submit", False)) and current_job_id:
            journal.mark(current_job_id, ABORTED_BEFORE_SUBMIT, platform=current_app)
        emit(exc.as_event())
        if current_job_id:
            journal.set_state(current_job_id, "needs_human")
        return EXIT_NEEDS
    except NeedsCode as exc:
        emit(exc.as_event())
        if current_job_id:
            journal.set_state(current_job_id, "needs_code")
        return EXIT_NEEDS
    except Exception as exc:
        if (before_flow or getattr(exc, "before_submit", False)) and current_job_id:
            journal.mark(current_job_id, ABORTED_BEFORE_SUBMIT, platform=current_app)
        if current_job_id:
            journal.set_state(current_job_id, "failed")
        emit({"t": "error", "job": current_job_id, "app": current_app, "action": action, "reason": f"{type(exc).__name__}: {exc}"})
        raise
    finally:
        if prev_timeout is not None:
            try:
                restore_screen_timeout(phone, args.user, prev_timeout)
            except Exception:  # noqa: BLE001
                pass
        health_stack.close()
        _cleanup_space(phone, screen=locals().get("screen"), restore_tz=True, allow_relink_past_limit=True)


def _resolve_signup_dob(args: argparse.Namespace, *, rng: random.Random | None = None) -> tuple[int, int, int]:
    """Return explicit CLI DOB or a randomized realistic adult DOB (never hardcoded 2001-05-14)."""
    r = rng or random.Random()
    year = getattr(args, "birth_year", None)
    month = getattr(args, "birth_month", None)
    day = getattr(args, "birth_day", None)
    y = int(year) if year is not None else r.randint(1995, 2004)
    m = int(month) if month is not None else r.randint(1, 12)
    max_d = calendar.monthrange(y, m)[1]
    d = min(int(day), max_d) if day is not None else r.randint(1, min(28, max_d))
    return y, m, d


def _ensure_vpn_up(phone, screen, user: int, emit, wait_s: float = 30.0) -> None:
    """Wake SFA when a space's always-on VPN slept in the background so lockdown doesn't block login."""
    from .vpn import SFA_PACKAGE

    state = vpn_state(phone, user)
    if state.get("up"):
        return
    configured_app = str(state.get("always_on_app") or "").strip()
    if configured_app != SFA_PACKAGE:
        unreadable_on_live = (
            not isinstance(phone, FakePhone)
            and user != 0
            and configured_app in ("", "null")
        )
        if not (unreadable_on_live or state.get("lockdown") or "unreadable" in str(state.get("detail") or "").lower()):
            return
    emit({"t": "info", "name": "vpn wake", "user": user})
    phone.start_app(SFA_PACKAGE, user)
    deadline = time.monotonic() + wait_s
    while time.monotonic() < deadline:
        state = vpn_state(phone, user)
        if state.get("up"):
            emit({"t": "info", "name": "vpn wake", "user": user, "up": True})
            return
        if screen is not None:
            try:
                _tap_start_if_present(screen, emit, phone=phone, user=user)
            except Exception as exc:  # noqa: BLE001
                from .adb import _is_fatal_adb_guard

                if _is_fatal_adb_guard(exc):
                    raise
        time.sleep(2.0)
    raise RobotError(f"VPN for user {user} did not wake up under lockdown")


def _extract_gmail_code(dump: str) -> str:
    """Return a 6-digit verification code from a Gmail notification block, if present."""
    keywords = ("verify", "verification", "code", "tiktok", "instagram", "google", "security", "confirm", "login")
    in_gmail = False
    block_lines: list[str] = []
    for raw in dump.splitlines():
        if "NotificationRecord(" in raw:
            if in_gmail and block_lines:
                found = _code_from_lines(block_lines, keywords)
                if found:
                    return found
            in_gmail = "pkg=com.google.android.gm" in raw
            block_lines = [raw] if in_gmail else []
        elif in_gmail:
            block_lines.append(raw)
    if in_gmail and block_lines:
        return _code_from_lines(block_lines, keywords)
    return ""


def _code_from_lines(lines: list[str], keywords: tuple[str, ...]) -> str:
    relevant = [
        line for line in lines
        if any(k in line for k in ("android.title", "android.text", "android.bigText", "tickerText"))
    ]
    text = " ".join(relevant)
    low = text.lower()
    if not any(word in low for word in keywords):
        return ""
    match = re.search(r"\b(\d{6})\b", text)
    return match.group(1) if match else ""


def _poll_gmail_notification_code(phone, emit, wait_s: float = 45.0) -> str:
    """Poll Android's Gmail notifications when stdin is non-interactive so unattended logins read OTPs or fail cleanly."""
    emit({"t": "info", "name": "code", "note": "polling Gmail notifications for 6-digit code (45s)"})
    deadline = time.monotonic() + wait_s
    while time.monotonic() < deadline:
        try:
            dump = phone.shell("dumpsys notification --noredact", timeout=20)
            code = _extract_gmail_code(dump)
            if code:
                emit({"t": "info", "name": "code", "source": "gmail_notification"})
                return code
        except Exception:  # noqa: BLE001 - unreadable notification service falls through cleanly
            pass
        time.sleep(3.0)
    return ""


def cmd_post(args: argparse.Namespace, settings: Settings) -> int:
    phone, _ = build(args, settings)
    is_fake = isinstance(phone, FakePhone)
    screen = screen_for(phone, settings)
    journal = Journal(settings.db_path)
    job_id = args.job or f"post-{uuid.uuid4().hex[:8]}"
    journal.start_job(job_id, "post", payload={"user": args.user, "video": str(args.video)})
    preflight = _run_preflight_health(
        phone,
        settings,
        target_user=args.user,
        emit_fn=emit,
        screen=screen,
        journal=journal,
        job_id=job_id,
        platform=args.platform,
        is_fake=is_fake,
    )
    if not preflight.ok:
        _close_preflight_resources(phone=phone, screen=screen, journal=journal)
        return EXIT_NEEDS
    health_stack = ExitStack()
    health_stack.enter_context(
        attach_in_run_health_guard(
            phone,
            screen,
            target_user=args.user,
            config=getattr(settings, "health", None),
            emit=emit,
            sleep=(lambda _s: None) if is_fake else time.sleep,
        )
    )
    try:
        enter_space(phone, args.user)
        if args.leakcheck:
            from .leakcheck import check_g2g, check_us

            if args.user == 0:
                leak = check_g2g(phone, screen, settings.shots_dir)
            else:
                leak = check_us(phone, screen, args.user, expected_ip=args.expected_ip, shots_dir=settings.shots_dir)
            emit({"t": "leakcheck", **leak.as_dict()})
            if not leak.ok:
                emit({"t": "done", "post": args.upload_id, "outcome": FAILED, "reason": "leak check failed"})
                return EXIT_ERROR

        length = args.length or video_length(args.video)
        remote = push_video(phone, args.video, args.user)
        media_uri = find_media_uri(phone, args.user, remote)
        emit({"t": "info", "name": "video pushed", "remote": remote, "length_s": length, "media_uri": media_uri})

        caption_text = args.caption
        if args.caption_file:
            caption_text = Path(args.caption_file).read_text(encoding="utf-8-sig")
        caption, tags = split_caption(caption_text)
        if args.hashtags:
            tags = [t.strip() for t in args.hashtags.split(",") if t.strip()]
        spec = PostSpec(
            upload_id=args.upload_id,
            platform=args.platform,
            video=args.video,
            length_s=length,
            caption=caption,
            hashtags=tags,
            sound=args.sound,
            sound_required=args.sound_required,
            media_uri=media_uri,
        )
        if args.platform == "tiktok":
            package = args.package or tiktok_package(args.user)
            poster = TikTokPoster(
                phone, screen, journal, job_id, package=package, user=args.user, emit=emit, shots_dir=settings.shots_dir
            )
        elif args.platform == "instagram":
            from .post.instagram import INSTAGRAM as INSTAGRAM_PACKAGE, InstagramPoster

            poster = InstagramPoster(
                phone, screen, journal, job_id, package=args.package or INSTAGRAM_PACKAGE, user=args.user,
                emit=emit, shots_dir=settings.shots_dir,
            )
        else:
            from .post.youtube import YOUTUBE as YOUTUBE_PACKAGE, YouTubePoster

            poster = YouTubePoster(
                phone, screen, journal, job_id, package=args.package or YOUTUBE_PACKAGE, user=args.user,
                emit=emit, shots_dir=settings.shots_dir,
            )
        result = poster.post(spec, dry_run=args.dry_run)
        journal.set_state(job_id, "done" if result.ok else result.outcome)
        emit(result.as_event())
        return EXIT_OK if result.ok or result.outcome == "dry_run" else EXIT_ERROR
    except NeedsHuman as exc:
        emit(exc.as_event())
        journal.set_state(job_id, "needs_human")
        return EXIT_NEEDS
    finally:
        health_stack.close()
        _cleanup_space(phone, screen=locals().get("screen"), restore_tz=False, allow_relink_past_limit=False)
        try:
            journal.close()
        except Exception:  # noqa: BLE001
            pass


def cmd_screen(args: argparse.Namespace, settings: Settings) -> int:
    """What is on the phone now: the texts uiautomator2 can see (short), and optionally a screenshot.

    This is the tool for writing and fixing a step's signature on a real app version ( section 6.2).
    """
    phone, _ = build(args, settings)
    switched = getattr(args, "user", None) is not None
    if switched:
        enter_space(phone, args.user)
    try:
        screen = screen_for(phone, settings)
        package, fore_user = phone.fore_app()
        emit({"t": "info", "name": "in front", "package": package or "?", "user": fore_user})
        elements = screen.elements()
        rows = [
            {"text": e.text, "desc": e.desc, "id": e.resource_id, "bounds": list(e.bounds), "clickable": e.clickable}
            for e in elements
            if e.text or e.desc or e.clickable
        ]
        if args.json:
            emit({"t": "screen", "count": len(rows), "elements": rows[: args.limit]})
        else:
            for row in rows[: args.limit]:
                label = row["text"] or row["desc"]
                line = f"{label!r:45.45}  id={row['id'][-40:]:40.40}  {row['bounds']}"
                # a Windows console may not speak emoji (cp1252); the text must still be readable
                print(line.encode("ascii", "backslashreplace").decode("ascii"))
        if args.shot:
            path = settings.shots_dir / "screen.png"
            screen.screenshot(path)
            print(f"screenshot: {path}")
        if args.save_as:
            from .screens import save_screen

            # The phone is already in the right state (the user put the screen there); save it as-is.
            path = _save_fixture(args.save_as, screen)
            print(f"fixture: {path}")
        return EXIT_OK
    finally:
        if switched and not getattr(args, "keep_space", False):
            leave_space(phone)


def _save_fixture(name: str, screen) -> Path:
    """Write what the screen shows as a fixture the signature tests replay (read-only)."""
    import json as _json

    from robotapp.screens import FIXTURES

    elements = screen.elements()
    body = {
        "name": name,
        "size": list(screen.size()),
        "elements": [
            {
                "text": e.text,
                "desc": e.desc,
                "resource_id": e.resource_id,
                "bounds": list(e.bounds),
                "clickable": e.clickable,
                "enabled": e.enabled,
            }
            for e in elements
        ],
    }
    FIXTURES.mkdir(parents=True, exist_ok=True)
    path = FIXTURES / f"{name}.json"
    path.write_text(_json.dumps(body, ensure_ascii=False, indent=1), encoding="utf-8")
    return path


def _recover_vpn_in_run(phone, screen, user: int, emit, *, wait_s: float, clock, sleep) -> bool:
    from .vpn import SFA_PACKAGE, start_recovery_app, vpn_failure_snapshot, vpn_ready, vpn_state

    started = clock()
    deadline = started + wait_s
    live_phone = isinstance(phone, AdbPhone)

    def check() -> dict:
        try:
            return vpn_state(phone, user, deadline=deadline) if live_phone else vpn_state(phone, user)
        except Exception as exc:  # noqa: BLE001 - keep polling if a probe fails
            from .adb import _is_fatal_adb_guard

            if _is_fatal_adb_guard(exc):
                raise
            return {"up": False, "detail": f"{type(exc).__name__}: {str(exc)[:120]}"}

    def foreground_user_matches() -> bool:
        remaining = deadline - clock()
        if remaining <= 0:
            return False
        try:
            if live_phone:
                # Windows ADB subprocess spawn over mDNS often exceeds 0.5 s (caused nd_ig_2 false fail).
                user_timeout = min(3.0, remaining) if remaining >= 2.0 else max(0.5, remaining)
                return phone.shell("am get-current-user", timeout=user_timeout).strip() == str(user)
            return phone.current_user() == user
        except Exception as exc:  # noqa: BLE001 - absent or unreadable user cannot confirm recovery
            from .adb import _is_fatal_adb_guard

            if _is_fatal_adb_guard(exc):
                raise
            return False

    def recovered(state: dict) -> bool:
        if not vpn_ready(state) or not foreground_user_matches():
            return False
        if not live_phone and clock() > deadline:
            return False
        emit({"t": "info", "name": "vpn ok", "user": user, "elapsed_s": round(clock() - started, 2)})
        return True

    state = check()
    if recovered(state):
        return True
    emit({"t": "warning", "name": "vpn recovering", "user": user, **state})
    grace = min(started + 2.0, deadline) - clock()
    if grace > 0:
        sleep(grace)
    if clock() < deadline:
        state = check()
        if recovered(state):
            return True

    phase = "stored_profile"
    second_nudge_done = False

    def _nudge_sfa() -> None:
        nonlocal phase
        if phone is None or clock() >= deadline:
            return
        try:
            if not foreground_user_matches():
                phase = "user_not_in_foreground"
                return
            phase = "stored_profile"
            start_recovery_app(phone, SFA_PACKAGE, user, min(3.0, max(1.0, deadline - clock())))
            if screen is not None and clock() < deadline:
                if live_phone:
                    _tap_start_if_present(screen, emit, phone=phone, user=user, deadline=deadline)
                else:
                    _tap_start_if_present(screen, emit, phone=phone, user=user)
        except Exception as exc:  # noqa: BLE001 - Android may still start the stored profile on its own
            from .adb import _is_fatal_adb_guard

            if _is_fatal_adb_guard(exc):
                raise
            emit({"t": "warning", "name": "sfa start failed", "user": user, "reason": str(exc)[:120]})

    _nudge_sfa()

    while clock() < deadline:
        state = check()
        if recovered(state):
            return True
        if live_phone and not second_nudge_done and (clock() - started) >= 5.0:
            second_nudge_done = True
            _nudge_sfa()
            state = check()
            if recovered(state):
                return True
        remaining = deadline - clock()
        if remaining > 0:
            sleep(min(0.5, remaining))
    elapsed = round(clock() - started, 2)
    emit({"t": "warning", "name": "vpn recovery failed", "user": user, "elapsed_s": elapsed,
          "phase": phase, **state, "snapshot": vpn_failure_snapshot(phone, user)})
    return False


def ensure_vpn(phone, screen, chameleon, settings, user: int, proxy_id: str, emit, rebuild=None,
               wait_s: float | None = None, sleep=time.sleep, *, in_run: bool = False, clock=time.monotonic,
               require_lockdown: bool = False, strict_proxy: bool = False) -> bool:
    """Before a space's first post: the VPN must be up, always-on and locked down. Rebuild it once if not.

    A healthy VPN on ANOTHER proxy is not ready: a space keeps its old tunnel when a brand with a different
    proxy moves in, so the space is rebuilt when the recorded proxy is not ``proxy_id``. ``strict_proxy``
    (slot jobs) also rebuilds when nothing recorded which proxy the space uses.

    2026-11-30: Speed's space showed "Disconnected from always-on VPN" and Timmy's Instagram upload sat
    73 minutes until the VPN was rebuilt by hand. With lockdown on nothing leaks, but nothing uploads
    either. Returns False when the VPN is still not up (the sitting must not post then).
    """
    from .adb import _is_fatal_adb_guard
    from .vpn import SFA_PACKAGE, bound_proxy, vpn_ready, vpn_state, whitelist_doze

    if in_run:
        return _recover_vpn_in_run(phone, screen, user, emit, wait_s=10.0 if wait_s is None else wait_s,
                                   clock=clock, sleep=sleep)
    wait_s = 25.0 if wait_s is None else wait_s
    bound = bound_proxy(settings, user)
    other_proxy = bool(proxy_id) and bound != proxy_id and (bool(bound) or strict_proxy)
    if other_proxy:
        emit({"t": "warning", "name": "vpn on another proxy", "user": user, "bound": bound[:8], "wanted": proxy_id[:8]})
        wait_s = 0.0

    waited = 0.0
    state = vpn_state(phone, user)
    # Retry an unreadable initial vpn_state hiccup (always_on_app="" and sfa_alive=None) before
    # skipping the 25s wait loop or triggering a destructive rebuild.
    while (
        not vpn_ready(state)
        and not state.get("always_on_app")
        and state.get("sfa_alive") is None
        and waited < min(wait_s, 3.0)
    ):
        step = min(1.5, wait_s - waited)
        if step <= 0:
            break
        sleep(step)
        waited += step
        state = vpn_state(phone, user)
    # 2026-12-01: Android stops a space in the background, and its always-on VPN comes back by itself a
    # few seconds after the robot enters the space again. Wait for that (or kick dead SFA awake) before
    # paying for a full profile rebuild.
    if not other_proxy and not vpn_ready(state) and state.get("always_on_app") == SFA_PACKAGE and state.get("lockdown"):
        if state.get("sfa_alive") in (False, None) and phone is not None:
            emit({"t": "warning", "name": "sfa dead, restarting", "user": user})
            try:
                phone.start_app(SFA_PACKAGE, user)
            except Exception as exc:  # noqa: BLE001
                if _is_fatal_adb_guard(exc):
                    raise
                emit({"t": "warning", "name": "sfa start failed", "user": user, "reason": str(exc)[:120]})
            whitelist_doze(phone, SFA_PACKAGE)
        polls = 0
        restarted_mid = False
        while waited < wait_s and not vpn_ready(state):
            step = min(2.5, wait_s - waited)
            if step <= 0:
                break
            sleep(step)
            waited += step
            polls += 1
            if screen is not None and (polls == 1 or polls % 2 == 1):
                try:
                    _tap_start_if_present(screen, emit, phone=phone, user=user)
                except Exception as exc:  # noqa: BLE001
                    if _is_fatal_adb_guard(exc):
                        raise
            state = vpn_state(phone, user)
            if not vpn_ready(state) and not restarted_mid and waited >= (wait_s / 2.0) and phone is not None:
                restarted_mid = True
                try:
                    phone.start_app(SFA_PACKAGE, user)
                except Exception as exc:  # noqa: BLE001
                    if _is_fatal_adb_guard(exc):
                        raise
    if vpn_ready(state) and not other_proxy:
        emit({"t": "info", "name": "vpn ok", "user": user})
        return True
    emit({"t": "warning", "name": "vpn not ready", "user": user, **state})
    log.warning("vpn not ready (user %s): up=%s always_on=%s lockdown=%s sfa_alive=%s detail=%s", user,
                state.get("up"), state.get("always_on_app"), state.get("lockdown"), state.get("sfa_alive"),
                state.get("detail"))
    if not proxy_id:
        emit({"t": "warning", "name": "vpn", "reason": "the sitting gives no proxy_id: cannot rebuild the VPN"})
        return not require_lockdown and bool(state.get("up"))
    rebuild = rebuild or (lambda: setup_vpn(phone, screen, chameleon, settings, user, proxy_id, emit))
    # Two tries: 2026-12-01 the first rebuild in Timmy's space met SFA's first-start screens and the
    # profile was never fetched; the second try went through.
    for attempt in (1, 2):
        try:
            state = rebuild()
        except Exception as exc:  # noqa: BLE001 - Chameleon off, adb hiccup: report it, do not post blind
            if _is_fatal_adb_guard(exc):
                raise
            emit({"t": "error", "name": "vpn rebuild", "try": attempt, "reason": f"{type(exc).__name__}: {str(exc)[:200]}"})
            log.error("vpn rebuild try %d failed (user %s): %s: %s", attempt, user, type(exc).__name__, str(exc)[:300])
            state = {"up": False}
            continue
        emit({"t": "vpn", "try": attempt, **state})
        log.info("vpn rebuild try %d (user %s): up=%s detail=%s", attempt, user, state.get("up"),
                 state.get("detail") or state.get("reason"))
        if state.get("up") and (not require_lockdown or vpn_ready(vpn_state(phone, user))):
            bind_proxy(settings, user, proxy_id)
            return True
    return False


def cmd_leave_space(args: argparse.Namespace, settings: Settings) -> int:
    """Switch back to owner user 0, stop secondary spaces, and restore Jakarta TZ / stayon=0."""
    phone, _ = build(args, settings)
    _cleanup_space(phone, restore_tz=True, allow_relink_past_limit=True)
    with _phone_cleanup(phone):
        try:
            user = _read_active_user(phone)
        except Exception:  # noqa: BLE001
            user = None
        try:
            running_secondary: list[int] | None = _running_secondary_users(phone)
        except Exception:  # noqa: BLE001
            running_secondary = None
    ok = user == 0 and running_secondary is not None and not running_secondary
    emit({"t": "leave_space", "current_user": user, "running_secondary": running_secondary, "ok": ok})
    return EXIT_OK if ok else EXIT_ERROR


def cmd_sitting(args: argparse.Namespace, settings: Settings) -> int:
    """One brand's sitting, from the JSON contract in PLAN section 8.2 (a file, or stdin).

    A sitting with ``"user": 0`` is G2G's: the owner user, no VPN ever, DND during the sitting.
    """
    from .g2g import G2GSitting
    from .sitting import Sitting, ensure_live_upload_sandwich, run as run_sitting

    raw_sitting = Path(args.file).read_text(encoding="utf-8-sig") if args.file else sys.stdin.read().lstrip("\ufeff")
    body = json.loads(raw_sitting)
    sitting = Sitting.from_json(body)
    if not getattr(args, "fake", False) and not getattr(args, "dry_run", False):
        ensure_live_upload_sandwich(sitting, body)
    if sitting.user is None:
        # Never guess the space. Without it the sitting runs in whichever user is in front - the
        # owner user, i.e. the user's own accounts (found on the phone, 2026-11-20: a throwaway's
        # Instagram post was one step away from landing on the user's personal account).
        emit({"t": "error", "reason": "the sitting does not say which user (space) to post in: refusing to guess"})
        return EXIT_ERROR
    started = time.monotonic()
    if sitting.network_mode == "router_ssid":
        phone, _ = build(args, settings, sync_wifi=False)
    else:
        phone, _ = build(args, settings)
    is_fake = bool(getattr(args, "fake", False))
    log.info("sitting start: phone found (%.1fs)", time.monotonic() - started)
    _wake_screen(phone)
    screen = screen_for(phone, settings)
    log.info("sitting start: screen attached (%.1fs)", time.monotonic() - started)
    chameleon = Chameleon(settings.chameleon_url, settings.chameleon_token)
    journal = Journal(settings.db_path)
    preflight = _run_preflight_health(
        phone,
        settings,
        target_user=sitting.user,
        emit_fn=emit,
        screen=screen,
        journal=journal,
        job_id=sitting.job_id,
        brand=sitting.brand,
        is_fake=is_fake or isinstance(phone, FakePhone),
    )
    if not preflight.ok:
        _cleanup_space(phone, screen=screen, restore_tz=False)
        try:
            journal.close()
        except Exception:  # noqa: BLE001
            pass
        return EXIT_NEEDS
    health_stack = ExitStack()
    health_guard = health_stack.enter_context(
        attach_in_run_health_guard(
            phone,
            screen,
            target_user=sitting.user,
            config=getattr(settings, "health", None),
            emit=emit,
            sleep=(lambda _s: None) if (is_fake or isinstance(phone, FakePhone)) else time.sleep,
        )
    )
    try:
        if sitting.user != 0:
            for pkg in ("com.ss.android.ugc.trill", "com.google.android.youtube"):
                try:
                    phone.force_stop(pkg, 0)
                except Exception:  # noqa: BLE001 - best effort per PLAN §7.2
                    pass
            target_tz = sitting.time_zone if sitting.time_zone and sitting.time_zone != timezone.JAKARTA else timezone.NEW_YORK
            try:
                timezone.to_us(phone, target_tz)
            except Exception as exc:  # noqa: BLE001 - keep existing sitting tests/resilience intact
                log.warning("sitting: could not set timezone %s: %s", target_tz, exc)
        if sitting.user is not None:
            enter_space(phone, sitting.user)
            if not is_fake and not isinstance(phone, FakePhone) and sitting.user > 0:
                reclaim_space_idle_bloat(phone, sitting.user, config=getattr(settings, "health", None))
            log.info("sitting start: in space %s (%.1fs)", sitting.user, time.monotonic() - started)
        def reattach():
            nonlocal screen
            existing_driver = getattr(screen, "input_driver", None)
            detacher = getattr(screen, "detach", None)
            if callable(detacher):
                try:
                    detacher()
                except Exception:  # noqa: BLE001
                    pass
            screen = screen_for(phone, settings, input_driver=existing_driver)
            health_guard.attach_screen(screen)
            return screen

        if sitting.user == 0:
            leak, results = G2GSitting(
                phone, screen, journal, chameleon, emit=emit, shots_dir=settings.shots_dir,
                incidents_dir=settings.data_dir / "incidents",
                reconnect_screen=reattach,
                cool_space=None if (args.dry_run or is_fake) else (lambda: _cool_screen_off(phone, emit)),
                skip_poster_engage_with_post_stay=bool(getattr(settings, "skip_poster_engage_with_post_stay", False)),
                reuse_prebrowse_app=bool(getattr(settings, "reuse_prebrowse_app", False)),
            ).run(sitting, dry_run=args.dry_run)
        elif sitting.network_mode == "router_ssid":
            from .vpn import connect_router_ssid

            log.info("sitting start: connecting upstream router_ssid %r (zero VpnService)", sitting.router_ssid)
            ssid_res = connect_router_ssid(
                phone,
                sitting.router_ssid,
                password=sitting.router_password,
                security=sitting.router_security,
                user=sitting.user,
                emit=emit,
            )
            if not ssid_res.get("ok"):
                emit({"t": "error", "reason": f"router_ssid check failed: {'; '.join(ssid_res.get('problems') or [])}"})
                return EXIT_ERROR
            results = run_sitting(
                sitting, phone, screen, journal, chameleon, emit, shots_dir=settings.shots_dir,
                dry_run=args.dry_run,
                vpn_ok=None,
                incidents_dir=settings.data_dir / "incidents",
                reconnect_screen=reattach,
                cool_space=(
                    None
                    if is_fake
                    else (
                        (lambda: _cool_secondary_space(phone, sitting.user, reattach, emit))
                        if args.dry_run
                        else (lambda: _cool_screen_off(phone, emit))
                    )
                ),
                skip_poster_engage_with_post_stay=bool(getattr(settings, "skip_poster_engage_with_post_stay", False)),
                reuse_prebrowse_app=bool(getattr(settings, "reuse_prebrowse_app", False)),
            )
        else:
            vpn_ok = lambda: True  # noqa: E731
            if not is_fake:
                log.info("sitting start: checking the space VPN")
                if not isinstance(phone, FakePhone) and sitting.user:
                    from .post.tiktok import tiktok_package
                    from .vpn import SFA_PACKAGE, ensure_standby_active

                    ensure_standby_active(phone, sitting.user, (
                        SFA_PACKAGE, "com.google.android.youtube", "com.instagram.android",
                        sitting.tiktok_package or tiktok_package(sitting.user),
                    ))
                if not ensure_vpn(phone, screen, chameleon, settings, sitting.user, sitting.proxy_id, emit):
                    emit({"t": "error", "reason": "the space's VPN is not up: not posting (nothing was pressed)"})
                    return EXIT_ERROR
                if not isinstance(phone, FakePhone):
                    from .vpn import MIN_VPN_UPLOAD_KBPS, ensure_vpn_speed

                    speed_ok, kbps = ensure_vpn_speed(
                        phone,
                        screen,
                        sitting.user,
                        sitting.proxy_id,
                        emit,
                        rebuild=lambda: setup_vpn(phone, screen, chameleon, settings, sitting.user, sitting.proxy_id, emit),
                    )
                    if not speed_ok:
                        measured = f"{kbps:.1f} KB/s" if kbps is not None else "unreadable"
                        why = (
                            f"space {sitting.user} VPN upload speed is {measured} "
                            f"(below {MIN_VPN_UPLOAD_KBPS:.0f} KB/s floor even after 1 rebuild): skipping brand"
                        )
                        emit({
                            "t": "needs",
                            "kind": "human",
                            "scope": "brand",
                            "reason_code": "vpn_slow",
                            "brand": sitting.brand,
                            "user": sitting.user,
                            "upload_kbps": kbps,
                            "floor_kbps": MIN_VPN_UPLOAD_KBPS,
                            "why": why,
                        })
                        return EXIT_NEEDS
                vpn_ok = lambda: ensure_vpn(phone, screen, chameleon, settings, sitting.user, sitting.proxy_id, emit)  # noqa: E731
            results = run_sitting(
                sitting, phone, screen, journal, chameleon, emit, shots_dir=settings.shots_dir,
                dry_run=args.dry_run,
                vpn_ok=vpn_ok,
                incidents_dir=settings.data_dir / "incidents",
                reconnect_screen=reattach,
                cool_space=(
                    None
                    if is_fake
                    else (
                        (lambda: _cool_secondary_space(phone, sitting.user, reattach, emit))
                        if args.dry_run
                        else (lambda: _cool_screen_off(phone, emit))
                    )
                ),
                skip_poster_engage_with_post_stay=bool(getattr(settings, "skip_poster_engage_with_post_stay", False)),
                reuse_prebrowse_app=bool(getattr(settings, "reuse_prebrowse_app", False)),
            )
    except NeedsHuman as stop:
        # Rule 6 (docs/self-healing.md §6): the sitting already said it once; say it if it did not.
        if not getattr(stop, "_emitted", False):
            emit(stop.as_event())
        return EXIT_NEEDS
    finally:
        if (
            health_guard.system_anr_count > 0
            or health_guard.healed_actions
            or (health_guard.last_snapshot is not None and health_guard.last_snapshot.has_telemetry())
        ):
            emit({"t": "health_summary", **health_guard.summary()})
        health_stack.close()
        _cleanup_space(phone, screen=screen, restore_tz=sitting.user != 0)
    return EXIT_OK if all(r.ok or r.outcome == "dry_run" for r in results) else EXIT_ERROR


def cmd_flush_space(args: argparse.Namespace, settings: Settings) -> int:
    """Bring a brand's space back to the front so paused uploads can finish (A2 / P1).

    Never presses Post, Share, or Create: wakes the space and its VPN, brings the target app(s)
    forward, and holds while bytes/progress advance until the release file appears or the upload
    completes. Always leaves the phone back on User 0 in Asia/Jakarta.
    """
    from .post.base import bring_app_to_front
    from .sitting import Sitting, hold as hold_sitting
    from .upload_watch import UploadProgressTracker

    user = int(args.user)
    packages = [p for p in (getattr(args, "packages", None) or []) if p]
    proxy_id = str(getattr(args, "proxy_id", "") or "")
    release_file = str(getattr(args, "release_file", "") or "")
    max_minutes = float(getattr(args, "max_minutes", 15.0) or 15.0)
    job_id = str(getattr(args, "job", "") or f"flush-u{user}-{uuid.uuid4().hex[:6]}")

    phone, _ = build(args, settings)
    _wake_screen(phone)
    screen = screen_for(phone, settings)
    chameleon = Chameleon(settings.chameleon_url, settings.chameleon_token)
    try:
        if user != 0:
            for pkg in ("com.ss.android.ugc.trill", "com.google.android.youtube"):
                try:
                    phone.force_stop(pkg, 0)
                except Exception:  # noqa: BLE001
                    pass
            try:
                timezone.to_us(phone, timezone.NEW_YORK)
            except Exception as exc:  # noqa: BLE001
                log.warning("flush-space: could not set timezone: %s", exc)
        enter_space(phone, user)
        vpn_ok = None
        if user != 0:
            if not ensure_vpn(phone, screen, chameleon, settings, user, proxy_id, emit):
                emit({"t": "error", "reason": f"space {user} VPN is not up: cannot flush paused uploads"})
                return EXIT_ERROR
            vpn_ok = lambda: ensure_vpn(phone, screen, chameleon, settings, user, proxy_id, emit)  # noqa: E731

        turn = [0]

        def _restore() -> None:
            if not packages:
                return
            pkg = packages[turn[0] % len(packages)]
            turn[0] += 1
            bring_app_to_front(phone, pkg, user)

        _restore()
        tracker = UploadProgressTracker()

        def _progress() -> dict[str, object]:
            return tracker.sample(phone, packages, user)

        tmp_release = release_file or str(settings.data_dir / f"{job_id}.norelease")
        sitting = Sitting(
            job_id=job_id,
            brand=f"flush-u{user}",
            posts=[],
            user=user,
            proxy_id=proxy_id,
            release_file=tmp_release,
            hold_minutes=max_minutes,
        )
        outcome = hold_sitting(
            sitting,
            emit,
            vpn_ok=vpn_ok,
            vpn_every_s=30.0,
            restore_app=_restore,
            progress=_progress,
            phone=phone,
        )
        emit({"t": "flush_space", "user": user, "packages": packages, "outcome": outcome})
        return EXIT_OK
    except NeedsHuman as stop:
        if not getattr(stop, "_emitted", False):
            emit(stop.as_event())
        return EXIT_NEEDS
    finally:
        _cleanup_space(phone, screen=screen, restore_tz=user != 0)


def cmd_warmup(args: argparse.Namespace, settings: Settings) -> int:
    """Run one native Android account warmup session inside 00:00-05:00 WIB (never posts)."""
    from .bridge_events import BridgeClient, WarmupBridgeSink
    from .vpn import ensure_standby_active, whitelist_doze
    from .warmup import InstagramWarmup, TikTokWarmup, WarmupSessionDriver, WarmupSpec, YouTubeWarmup
    from .warmup import creators
    from .warmup.base import SessionCutoff, brand_has_test_brand_cap
    from .warmup.fake_screen import FakeWarmupScreen
    from .warmup.first_post import PhoneGateReader, collect as collect_first_post
    from .warmup.organic_feed import (
        build_passive_feed_niche,
        get_organic_feed_collector,
        is_vtubers_nightly_eligible,
    )
    from .warmup.search_budget import default_ledger_path

    raw_warmup = Path(args.file).read_text(encoding="utf-8-sig") if args.file else sys.stdin.read().lstrip("\ufeff")
    body = json.loads(raw_warmup)
    as_day = getattr(args, "as_day", None)
    if as_day is not None:
        if int(as_day) < 1:
            raise RobotError(f"invalid --as-day {as_day!r}: must be >= 1")
        raw_brand_id = str(body.get("brand_id") or "").strip()
        raw_caps = body.get("caps") if isinstance(body.get("caps"), dict) else None
        if not brand_has_test_brand_cap(raw_brand_id, spec_caps=raw_caps):
            raise RobotError(
                f"refusing --as-day {as_day}: brand {raw_brand_id!r} does not have caps.test_brand=true"
            )
        body = dict(body)
        body["day_index"] = int(as_day)
    spec = WarmupSpec.from_json(body, force_test_mode=bool(getattr(args, "test_mode", False)))
    phone, _ = build(args, settings, mode="warmup")
    is_fake = isinstance(phone, FakePhone)
    screen = FakeWarmupScreen(spec) if is_fake else screen_for(phone, settings)
    chameleon = Chameleon(settings.chameleon_url, settings.chameleon_token)
    journal = Journal(settings.db_path)
    journal.start_job(
        spec.job_id,
        "warmup",
        brand=spec.brand,
        payload={"platform": spec.platform, "profile_id": spec.profile_id, "user": spec.user, "brand_id": spec.brand_id},
    )
    seed_events: list[dict] = []
    seed_event_types = {
        "seed_search_attempt", "seed_profile", "seed_watch", "seed_phase_done", "search_btn_missing", "feed_item",
    }
    audit_seed = spec.seed_and_steer and not (is_fake or spec.test_mode or build_mode())

    def warmup_emit(event: dict) -> None:
        emit(event)
        if audit_seed:
            if event["t"] == "warmup_done":
                seed_events.append({key: event[key] for key in ("t", "outcome", "watch_s")})
            elif event["t"] in seed_event_types:
                seed_events.append(event)

    outbox_path = None if (is_fake and settings.data_dir == REPO_ROOT / "data" and not settings.bridge_url) else settings.bridge_outbox_path
    bridge_client = BridgeClient(settings.bridge_url, settings.bridge_token, outbox_path=outbox_path)
    bridge_sink = WarmupBridgeSink(
        bridge_client,
        brand_id=spec.brand_id or spec.brand,
        user=spec.user,
        app=spec.platform,
        job_id=spec.job_id,
        profile_id=spec.profile_id,
        day_index=spec.day_index,
        target_watch_s=int(spec.targets.get("watch_time_s") or 0) or None,
    )
    package = ""
    driver = None
    if not is_fake:
        closed = close_idle_owner_apps(phone)
        emit({"t": "info", "name": "idle_owner_apps_closed", "asked": closed})
    preflight = _run_preflight_health(
        phone,
        settings,
        target_user=spec.user,
        emit_fn=warmup_emit,
        screen=screen,
        journal=journal,
        job_id=spec.job_id,
        brand=spec.brand,
        platform=spec.platform,
        profile_id=spec.profile_id,
        is_fake=is_fake,
    )
    if not preflight.ok:
        _cleanup_space(phone, screen=screen, restore_tz=False, allow_relink_past_limit=True)
        try:
            journal.close()
        except Exception:  # noqa: BLE001
            pass
        return EXIT_NEEDS
    health_stack = ExitStack()
    health_stack.enter_context(
        attach_in_run_health_guard(
            phone,
            screen,
            target_user=spec.user,
            config=getattr(settings, "health", None),
            emit=warmup_emit,
            sleep=(lambda _s: None) if is_fake else time.sleep,
        )
    )
    try:
        if spec.user != 0:
            for pkg in ("com.ss.android.ugc.trill", "com.google.android.youtube"):
                try:
                    phone.force_stop(pkg, 0)
                except Exception:  # noqa: BLE001
                    pass
            # Critical geo-consistency fix (Flag #11 root cause): US spaces MUST match US timezone before launching apps.
            target_tz = spec.time_zone if spec.time_zone and spec.time_zone != timezone.JAKARTA else timezone.NEW_YORK
            timezone.to_us(phone, target_tz)
        _wake_screen(phone)
        enter_space(phone, spec.user)
        if not is_fake:
            if spec.user > 0:
                reclaim_space_idle_bloat(phone, spec.user, config=getattr(settings, "health", None))
            restore_stock_ime(phone, spec.user)
        if spec.user == 0:
            if not is_fake and vpn_state(phone, 0).get("up"):
                journal.set_state(spec.job_id, "failed")
                emit({"t": "error", "reason_code": "owner_vpn_active", "reason": "owner user 0 has an active VPN; refusing G2G warmup"})
                return EXIT_ERROR
            vpn_ok = None
        elif is_fake:
            vpn_ok = None
        else:
            ensure_standby_active(phone, spec.user)
            whitelist_doze(phone)
            if not ensure_vpn(phone, screen, chameleon, settings, spec.user, spec.proxy_id, emit, wait_s=25.0,
                              require_lockdown=True):
                journal.set_state(spec.job_id, "failed")
                emit({"t": "error", "reason_code": "vpn_down", "reason": f"space {spec.user} VPN is not up: refusing warmup"})
                return EXIT_ERROR
            vpn_ok = lambda: ensure_vpn(phone, screen, chameleon, settings, spec.user, spec.proxy_id, emit, in_run=True)  # noqa: E731

        # Detach UiAutomation before opening social apps so AccessibilityManager.isEnabled() starts false
        # (prevents Instagram X.00iV from latching permanent is_accessibility_enabled=true on cold start).
        detach_pre = getattr(screen, "detach", None)
        if callable(detach_pre):
            try:
                detach_pre()
            except Exception:  # noqa: BLE001
                pass

        if as_day is not None:
            warmup_emit({"t": "info", "name": "as_day_override", "brand_id": spec.brand_id, "day_index": spec.day_index})
        if is_fake:
            ledger_path = None
        elif as_day is not None:
            ledger_path = settings.data_dir / "as_day_ledgers" / f"{spec.brand_id}-day-{spec.day_index}.json"
        else:
            ledger_path = default_ledger_path(settings.data_dir)
        driver = WarmupSessionDriver(
            spec,
            phone,
            screen,
            warmup_emit,
            ensure_vpn=vpn_ok,
            shots_dir=settings.shots_dir,
            search_ledger_path=ledger_path,
            query_memory_path=spec.query_memory_path or (None if is_fake else settings.query_memory_path),
            watched_memory_path=spec.watched_memory_path or (None if is_fake else settings.watched_memory_path),
            bridge_url=spec.bridge_url or ("" if is_fake else settings.bridge_url),
            bridge_token="" if is_fake else settings.bridge_token,
            bridge_outbox_path=spec.bridge_outbox_path or (None if is_fake else settings.bridge_outbox_path),
            sleep=(lambda _s: None) if is_fake else time.sleep,
            bridge_sink=bridge_sink,
        )
        bridge_sink.session_start(expected_handle=spec.account_handle)
        if spec.platform == "tiktok":
            worker = TikTokWarmup(driver, journal=journal)
        elif spec.platform == "instagram":
            worker = InstagramWarmup(driver, journal=journal)
        else:
            worker = YouTubeWarmup(driver, journal=journal)
        package = worker.package
        driver.app_package = package or ""
        if is_fake:
            worker.poster._open = lambda: None  # skip real-phone splash sleep in fake integration runs
        result = worker.run()
        evidence = None
        if spec.first_post_checks is not None and result.outcome == "done":
            try:
                evidence = collect_first_post(worker, spec.first_post_checks.get("expected_likes") or [])
                result.battery_temp_c = driver.last_battery_temp_c
            except SessionCutoff as stop:
                result = driver.build_result("partial", reason=str(stop), reason_code=stop.reason_code)
        feed = evidence.get("feed", {}).get("value") if evidence is not None else None
        explicit_sample = bool(getattr(args, "sample_feed_niche", False))
        if (evidence is None and explicit_sample and result.outcome == "done"
                and spec.user != 0 and not (is_fake or spec.test_mode or build_mode())):
            try:
                feed = PhoneGateReader(worker).feed()
            except (OutsideWindow, LockHeld, AdbLinkLostError, NonRecoverableStop):
                raise
            except (SessionCutoff, NeedsHuman) as stop:
                reason_code = stop.reason_code if isinstance(stop, SessionCutoff) else getattr(stop, "kind", "needs_human")
                warmup_emit({"t": "warning", "name": "feed niche sample stopped", "reason_code": reason_code,
                             "reason": str(stop), "app": spec.platform, "profile_id": spec.profile_id})
            except Exception as exc:  # noqa: BLE001 - a sample failure must preserve the completed warmup result
                log.warning("warmup: feed niche sample failed for %s (%s)", spec.profile_id, type(exc).__name__)
        if feed is not None:
            feed = feed[:20]
            brand_ref = driver.brand_ref()
            hits = sum(
                bool(str(item.get("image_reason") or "").strip())
                or creators.is_niche(
                    item.get("niche_text") or item["text"],
                    brand_ref,
                    spec.niche_keywords,
                    creator_handle=item.get("creator") or "",
                    ocr_text=item.get("ocr_text") or "",
                )
                for item in feed
            )
            total = len(feed)
            result.feed_niche = {"hits": hits, "total": total, "pct": round(100.0 * hits / total, 1) if total else None}
            warmup_emit({"t": "feed_niche", "app": spec.platform, "profile_id": spec.profile_id, **result.feed_niche})
        elif (
            evidence is None
            and not explicit_sample
            and spec.first_post_checks is None
            and is_vtubers_nightly_eligible(
                spec,
                is_fake=is_fake,
                is_build=build_mode(),
                verified_handle=driver.handle,
                outcome=result.outcome,
            )
        ):
            result.feed_niche = build_passive_feed_niche(
                get_organic_feed_collector(driver),
                spec=spec,
                driver=driver,
                day_index_provided=body.get("day_index") is not None,
            )
            warmup_emit({"t": "feed_niche", "app": spec.platform, "profile_id": spec.profile_id, **result.feed_niche})
        journal.set_state(spec.job_id, "done" if result.ok else "failed")
        event = result.as_event()
        if evidence is not None:
            event["first_post_evidence"] = evidence
        warmup_emit(event)
        bridge_sink.on_runner_event(event)
        return EXIT_OK if result.ok else EXIT_ERROR
    except NeedsHuman as stop:
        reason_code = getattr(stop, "kind", "needs_human") or "needs_human"
        emit({
            **stop.as_event(),
            "reason_code": reason_code,
            "profile_id": spec.profile_id,
            "platform": spec.platform,
            "brand": spec.brand,
        })
        bridge_sink.session_end(
            outcome="guard_fail" if reason_code in ("account_guard", "wrong_account", "needs_signup") else "needs_human",
            watch_s=int(getattr(driver, "watch_s", 0) or 0),
            videos_seen=int(getattr(driver, "videos_seen", 0) or 0),
            likes=int(getattr(driver, "likes", 0) or 0),
            saves=int(getattr(driver, "saves", 0) or 0),
            follows=int(getattr(driver, "follows", 0) or 0),
            subscribes=int(getattr(driver, "subscribes", 0) or 0),
            comments=int(getattr(driver, "comments", 0) or 0),
            off_niche_videos=int(getattr(driver, "off_niche_videos", 0) or 0),
            handle=getattr(driver, "handle", None),
            reason=str(stop),
            reason_code=reason_code,
            temp_c=getattr(driver, "last_battery_temp_c", None),
        )
        journal.set_state(spec.job_id, "needs_human")
        return EXIT_NEEDS
    except Exception as exc:
        bridge_sink.session_end(
            outcome="failed",
            watch_s=int(getattr(driver, "watch_s", 0) or 0),
            videos_seen=int(getattr(driver, "videos_seen", 0) or 0),
            handle=getattr(driver, "handle", None),
            reason=f"{type(exc).__name__}: {exc}",
            reason_code="error",
            temp_c=getattr(driver, "last_battery_temp_c", None),
        )
        raise
    finally:
        if seed_events:
            try:
                journal.mark(spec.job_id, "warmup_seed_evidence", platform=spec.platform, detail={"events": seed_events})
            except sqlite3.Error:
                log.warning("warmup: seed evidence could not be saved for %s", spec.job_id)
        health_stack.close()
        _cleanup_space(
            phone,
            screen=screen,
            restore_tz=True,
            stop_packages=(package,) if package else (),
            user=spec.user,
            allow_relink_past_limit=True,
        )


def cmd_swap_jobs(args: argparse.Namespace, settings: Settings) -> int:
    """Poll ClipMaker bridge for queued slot-swap jobs (or run one explicit job) and switch accounts."""
    from .bridge_events import BridgeClient, BridgeError
    from .slot_swap import SWAP_APP_ORDER, run_queued_swap_jobs, run_swap_job
    from .warmup import brand_files

    bridge_url = (getattr(args, "bridge_url", "") or settings.bridge_url or "").strip()
    bridge_token = (getattr(args, "bridge_token", "") or settings.bridge_token or "").strip()
    is_fake = bool(getattr(args, "fake", False))
    outbox_path = None if (is_fake and settings.data_dir == REPO_ROOT / "data" and not bridge_url) else settings.bridge_outbox_path
    bridge = BridgeClient(bridge_url, bridge_token, outbox_path=outbox_path)
    chameleon = Chameleon(settings.chameleon_url, settings.chameleon_token) if settings.chameleon_token else None

    raw_app = (getattr(args, "app", "") or "all").strip().lower()
    requested_apps: tuple[str, ...] | None = None
    if raw_app and raw_app != "all":
        requested_apps = tuple(a.strip() for a in raw_app.split(",") if a.strip())
    else:
        # The owner can hold an app back (2026-12-24: TikTok waits for the owner): {"apps": ["youtube", "instagram"]}
        try:
            only = json.loads((settings.data_dir / "swap_apps.json").read_text(encoding="utf-8")).get("apps")
            requested_apps = tuple(str(a) for a in only) or None if isinstance(only, list) else None
        except (OSError, ValueError, AttributeError):
            requested_apps = None

    dry_run = bool(getattr(args, "dry_run", False))
    lock_wait_s = float(getattr(args, "wait_lock", 60.0) or 60.0)
    password_env = str(getattr(args, "password_env", "") or "").strip()

    def _phone_factory():
        phone, _ = build(args, settings, mode="swap")
        scr = screen_for(phone, settings)
        return phone, scr

    local_file = (getattr(args, "file", "") or "").strip()
    local_brand = (getattr(args, "brand", "") or "").strip()
    if local_file or local_brand:
        require_window("swap")
        if local_file:
            job = json.loads(Path(local_file).read_text(encoding="utf-8"))
        else:
            doc = brand_files.find_brand(local_brand)
            if doc is None:
                emit({"t": "error", "reason": f"brand file not found for {local_brand!r}"})
                return EXIT_ERROR
            user_val = getattr(args, "user", None)
            if user_val is None:
                user_val = (doc.get("device") or {}).get("phone_space_user")
            job = {
                "job_id": (getattr(args, "job_id", "") or f"swap-local-{uuid.uuid4().hex[:8]}"),
                "brand_id": doc["brand_id"],
                "user": user_val,
            }
        lock = PhoneLock(fallback=settings.data_dir / "phone.lock")
        try:
            lock.acquire(wait_s=lock_wait_s)
        except LockHeld as exc:
            emit({"t": "error", "reason_code": "lock_held", "reason": str(exc)})
            return EXIT_LOCKED
        journal: Journal | None = None
        try:
            try:
                write_status(settings.data_dir / "status.json", {"job": "swap-jobs", "state": "running", "pid": os.getpid()})
            except OSError as exc:
                log.warning("could not write running status.json: %s", exc)
            phone, scr = _phone_factory()
            journal = Journal(settings.db_path)
            outcome = run_swap_job(
                job,
                phone=phone,
                screen=scr,
                settings=settings,
                journal=journal,
                chameleon=chameleon,
                bridge=bridge,
                emit=emit,
                requested_apps=requested_apps,
                dry_run=dry_run,
                report_to_bridge=bool(local_file and job.get("job_id") and bridge.configured),
                password_env=password_env,
                sleep=(lambda _s: None) if is_fake else time.sleep,
            )
            emit(outcome.as_event())
            if outcome.state == "needs_you":
                return EXIT_NEEDS
            if outcome.state == "failed":
                return EXIT_ERROR
            return EXIT_OK
        finally:
            if journal is not None:
                try:
                    journal.close()
                except Exception as exc:  # noqa: BLE001
                    log.warning("could not close swap journal: %s", exc)
            try:
                lock.release()
            except Exception as exc:  # noqa: BLE001
                log.warning("could not release phone lock: %s", exc)
            try:
                write_status(settings.data_dir / "status.json", {"job": "swap-jobs", "state": "idle"})
            except Exception as exc:  # noqa: BLE001
                log.warning("could not write idle status.json: %s", exc)

    if not bridge.configured:
        emit({"t": "error", "reason": "CLIPMAKER_BRIDGE_URL is not configured (or pass --bridge-url / --brand / --file)"})
        return EXIT_ERROR

    try:
        outcomes = run_queued_swap_jobs(
            settings=settings,
            bridge=bridge,
            phone_factory=_phone_factory,
            chameleon=chameleon,
            emit=emit,
            requested_apps=requested_apps,
            job_id_filter=(getattr(args, "job_id", "") or "").strip(),
            dry_run=dry_run,
            lock_wait_s=lock_wait_s,
            password_env=password_env,
            sleep=(lambda _s: None) if is_fake else time.sleep,
        )
    except LockHeld as exc:
        emit({"t": "error", "reason_code": "lock_held", "reason": str(exc)})
        return EXIT_LOCKED
    except BridgeError as exc:
        emit({"t": "error", "reason_code": "bridge_unreachable", "reason": str(exc)})
        return EXIT_ERROR

    if any(o.state == "failed" for o in outcomes):
        return EXIT_ERROR
    if any(o.state == "needs_you" for o in outcomes):
        return EXIT_NEEDS
    return EXIT_OK


def cmd_guard_check(args: argparse.Namespace, settings: Settings) -> int:
    """Read-only phone account guard check across TikTok, Instagram, and YouTube for one brand."""
    from .bridge_events import BridgeClient
    from .slot_swap import SWAP_APP_ORDER, run_guard_check

    bridge_url = (getattr(args, "bridge_url", "") or settings.bridge_url or "").strip()
    bridge_token = (getattr(args, "bridge_token", "") or settings.bridge_token or "").strip()
    is_fake = bool(getattr(args, "fake", False))
    outbox_path = None if (is_fake and settings.data_dir == REPO_ROOT / "data" and not bridge_url) else settings.bridge_outbox_path
    bridge = BridgeClient(bridge_url, bridge_token, outbox_path=outbox_path)
    chameleon = Chameleon(settings.chameleon_url, settings.chameleon_token) if settings.chameleon_token else None

    raw_app = (getattr(args, "app", "") or "all").strip().lower()
    apps = SWAP_APP_ORDER if raw_app in ("", "all") else tuple(a.strip() for a in raw_app.split(",") if a.strip())

    phone, _ = build(args, settings, mode="swap")
    scr = screen_for(phone, settings)
    try:
        results = run_guard_check(
            brand_ref=args.brand,
            user=getattr(args, "user", None),
            apps=apps,
            phone=phone,
            screen=scr,
            settings=settings,
            chameleon=chameleon,
            bridge=bridge,
            emit=emit,
            sleep=(lambda _s: None) if is_fake else time.sleep,
        )
    except NonRecoverableStop as stop:
        emit(stop.as_event())
        return EXIT_NEEDS
    except NeedsHuman as nh:
        emit(nh.as_event())
        return EXIT_NEEDS
    all_ok = bool(results) and all(r.ok for r in results)
    emit({
        "t": "guard_check_done",
        "brand": args.brand,
        "ok": all_ok,
        "results": [
            {
                "app": r.platform,
                "user": r.user,
                "ok": r.ok,
                "expected_handle": r.expected_handle,
                "actual_handle": r.actual_handle,
                "reason": r.reason,
                "detail": r.detail,
            }
            for r in results
        ],
    })
    return EXIT_OK if all_ok else EXIT_NEEDS


def cmd_flush_outbox(args: argparse.Namespace, settings: Settings) -> int:
    """Deliver queued events from data/bridge_outbox.jsonl to ClipMaker bridge (no phone, any time)."""
    from .bridge_events import BridgeClient

    bridge_url = (getattr(args, "bridge_url", "") or settings.bridge_url or "").strip()
    bridge_token = (getattr(args, "bridge_token", "") or settings.bridge_token or "").strip()
    bridge = BridgeClient(bridge_url, bridge_token, outbox_path=settings.bridge_outbox_path)
    sent, remaining = bridge.flush_outbox()
    emit({
        "t": "bridge_outbox",
        "configured": bridge.configured,
        "sent": sent,
        "remaining": remaining,
    })
    return EXIT_OK if remaining == 0 else EXIT_ERROR


def cmd_views(args: argparse.Namespace, settings: Settings) -> int:
    """Read a post's views from its own profile (PLAN section 6.8): the newest tile's play count."""
    from .views import read_views

    phone, _ = build(args, settings)
    is_fake = isinstance(phone, FakePhone)
    _wake_screen(phone)
    screen = screen_for(phone, settings)
    package = tiktok_package(args.user) if args.platform == "tiktok" else (
        "com.instagram.android" if args.platform == "instagram" else ""
    )
    preflight = _run_preflight_health(
        phone,
        settings,
        target_user=args.user,
        emit_fn=emit,
        screen=screen,
        platform=args.platform,
        is_fake=is_fake,
    )
    if not preflight.ok:
        _cleanup_space(phone, screen=screen, restore_tz=False, allow_relink_past_limit=True)
        return EXIT_NEEDS
    health_stack = ExitStack()
    health_stack.enter_context(
        attach_in_run_health_guard(
            phone,
            screen,
            target_user=args.user,
            config=getattr(settings, "health", None),
            emit=emit,
            sleep=(lambda _s: None) if is_fake else time.sleep,
        )
    )
    try:
        if args.user != 0:
            try:
                timezone.to_us(phone, timezone.NEW_YORK)
            except Exception as exc:  # noqa: BLE001
                log.warning("views: could not set timezone: %s", exc)
        enter_space(phone, args.user)
        if args.user != 0:
            # A space's apps go out only through its VPN (lockdown): wake it, or the profile never loads.
            try:
                _ensure_vpn_up(phone, screen, args.user, emit)
            except RobotError as exc:
                emit({"t": "views", "upload_id": args.upload_id, "views": None, "reason": str(exc)})
                return EXIT_ERROR
        views = read_views(phone, screen, args.platform, args.user)
    except NeedsHuman as stop:
        emit(stop.as_event())
        return EXIT_NEEDS
    finally:
        health_stack.close()
        _cleanup_space(
            phone,
            screen=screen,
            restore_tz=args.user != 0,
            stop_packages=(package,) if (args.user != 0 and package) else (),
            user=args.user,
            allow_relink_past_limit=True,
        )
    if views is None:
        emit({"t": "views", "upload_id": args.upload_id, "views": None, "reason": "could not read the number"})
        return EXIT_ERROR
    emit({"t": "views", "upload_id": args.upload_id, "platform": args.platform, "views": views})
    return EXIT_OK


def cmd_status(args: argparse.Namespace, settings: Settings) -> int:
    journal = Journal(settings.db_path)
    job = journal.job(args.job) if args.job else None
    if job is None:
        emit({"t": "error", "reason": "no such job"})
        return EXIT_ERROR
    emit({"t": "job", **job, "events": [e.as_dict() for e in journal.events(args.job)]})
    return EXIT_OK


def cmd_incidents(args: argparse.Namespace, settings: Settings) -> int:
    """The incident bundles and unknown pop-ups on disk. Read-only: no phone, no lock, any time of day."""
    from . import incidents

    since = None
    if getattr(args, "since", ""):
        try:
            since = date.fromisoformat(args.since)
        except ValueError:
            emit({"t": "error", "reason": f"--since must be YYYY-MM-DD, not {args.since!r}"})
            return EXIT_ERROR
    summary = incidents.summarize_incidents(settings.data_dir / "incidents", since=since, platform=args.platform)
    if getattr(args, "incidents_json", False) or getattr(args, "json", False):
        print(json.dumps(summary, ensure_ascii=False, indent=2), flush=True)
    else:
        print(incidents.format_incidents_table(summary), flush=True)
    return EXIT_OK


def cmd_keyboard_calibrate(args: argparse.Namespace, settings: Settings) -> int:
    """Capture the open stock keyboard, run RapidOCR calibration, and save `data/keyboard_layout_<model>.json`."""
    from .keyboard import calibrate_keyboard, default_qwerty_layout, layout_path_for_model
    from .vision_screen import VisionScreen

    phone, _ = build(args, settings)
    if not phone.online():
        emit({"t": "error", "reason": "phone is offline"})
        return EXIT_ERROR

    model = phone.prop("ro.product.model") or "default"
    out_path = Path(args.output) if getattr(args, "output", "") else layout_path_for_model(settings.data_dir, model)
    user = getattr(args, "user", None)
    if args.fake:
        layout = default_qwerty_layout(1080, 2460, model=model, ime="fake")
        layout.calibrated = True
        layout.save(out_path)
        emit({"t": "keyboard_calibrated", "model": model, "path": str(out_path), "calibrated": True, "keys": len(layout.layers.get("alpha", {}))})
        return EXIT_OK

    if user is not None:
        enter_space(phone, user)
    uid = user if user is not None else phone.current_user()
    ime = restore_stock_ime(phone, uid) or ""
    screen = VisionScreen.connect(phone.serial, phone=phone, guard=phone.guard, adb=settings.adb)
    try:
        tap_fn = screen._driver_tap if screen.input_driver is not None else None
        layout = calibrate_keyboard(
            screen.capture_frame,
            model=model,
            ime=ime,
            output_path=out_path,
            tap_fn=tap_fn,
        )
        emit(
            {
                "t": "keyboard_calibrated",
                "model": layout.model,
                "ime": layout.ime,
                "path": str(out_path),
                "width": layout.width,
                "height": layout.height,
                "calibrated": layout.calibrated,
                "alpha_keys": len(layout.layers.get("alpha", {})),
                "symbol_keys": len(layout.layers.get("symbols", {})),
            }
        )
        return EXIT_OK if layout.calibrated else EXIT_ERROR
    finally:
        screen.close()
        if user is not None and not getattr(args, "keep_space", False):
            leave_space(phone)


def cmd_clean_traces(args: argparse.Namespace, settings: Settings) -> int:
    """Kill `atx-agent`/`u2.jar`/`uiautomator`, clear accessibility, and optionally uninstall automation APKs."""
    phone, _ = build(args, settings)
    if not phone.online():
        emit({"t": "error", "reason": "phone is offline"})
        return EXIT_ERROR
    uid = getattr(args, "user", None)
    res = doctor.clean_automation_traces(
        phone,
        user_id=uid,
        uninstall_packages=bool(getattr(args, "uninstall", False)),
    )
    emit({"t": "clean_traces", **res})
    return EXIT_OK if res.get("ok") else EXIT_ERROR


# -- wiring ----------------------------------------------------------------------------------------
def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="robot", description="The phone robot (see PLAN.md)")
    p.add_argument("--fake", action="store_true", help="use the fake phone instead of adb")
    p.add_argument("--json", action="store_true", help="machine-readable output")
    sub = p.add_subparsers(dest="command", required=True)

    d = sub.add_parser("doctor", help="is the phone ready?")
    d.add_argument("--owner", action="store_true", help="check G2G's apps in the owner user")
    d.add_argument("--warmup", action="store_true", help="check against the 00:00-05:00 WIB warmup window")
    d.set_defaults(func=cmd_doctor)

    hl = sub.add_parser("health", help="read-only phone health preflight (RAM, swap, loadavg, uptime, top CPU, ANR, temp)")
    hl.add_argument("--user", type=int, default=None, help="optional target robot user (10-12) for opt-in --heal")
    hl.add_argument("--heal", action="store_true", help="allow safe robot-space self-heal + cool-down retries (never touches User 0)")
    hl.add_argument("--warmup", action="store_true", help="check against the 00:00-05:00 WIB warmup window")
    hl.add_argument("--account", action="store_true", help="check against the 10:00-23:30 WIB account window")
    hl.add_argument("--no-lock", action="store_true", help="skip taking PhoneLock (caller already holds the lock)")
    hl.set_defaults(func=cmd_health)

    w = sub.add_parser("window", help="is the robot inside 06:00-10:00 WIB?")
    w.add_argument("--warmup", action="store_true", help="check the 00:00-05:00 WIB warmup window instead")
    w.set_defaults(func=cmd_window)

    co = sub.add_parser("connect", help="find the phone after a reboot (mDNS, then the cable)")
    co.add_argument("--no-cable", action="store_true", help="do not try the USB cable fallback")
    co.set_defaults(func=cmd_connect)

    lk = sub.add_parser("lock", help="the shared phone lock")
    lk.add_argument("action", choices=("status", "take", "release"))
    lk.add_argument("--wait", type=float, default=0.0)
    lk.add_argument("--holder", default="robotapp", help="lock holder name for take/release")
    lk.set_defaults(func=cmd_lock)

    pr = sub.add_parser("provision", help="clean the phone and build one US space")
    pr.add_argument("--space-name", default="US 1")
    pr.add_argument("--proxy-id", default="")
    pr.add_argument("--clean", action="store_true", help="uninstall the auto-clicker and delete the old users")
    pr.add_argument("--delete-users", type=int, nargs="*", default=[10, 999])
    pr.add_argument("--musically-apk", default="")
    pr.add_argument("--apk-sha256", default="")
    pr.add_argument("--sfa-apk", default="", help="sing-box APK to install once (F-Droid, developer-signed)")
    pr.add_argument("--sfa-sha256", default="")
    pr.add_argument("--expected-ip", default="")
    pr.add_argument("--zone", default="", help="switch the phone's time zone before the leak check, e.g. America/New_York")
    pr.set_defaults(func=cmd_provision)

    vp = sub.add_parser("vpn", help="(re)build one space's VPN: import the profile, wait, lock it down")
    vp.add_argument("--user", type=int, required=True)
    vp.add_argument("--proxy-id", required=True)
    vp.add_argument("--protocol", choices=("http", "socks5"), default="", help="override proxy outbound protocol")
    vp.set_defaults(func=cmd_vpn)

    vc = sub.add_parser("vpn-check", help="is one space's VPN up? (starts the space in the background, never switches)")
    vc.add_argument("--user", type=int, required=True)
    vc.add_argument("--wait", type=float, default=30.0, help="seconds the always-on VPN gets to come up")
    vc.set_defaults(func=cmd_vpn_check)

    zn = sub.add_parser("zone", help="switch the phone's time zone")
    zn.add_argument("zone", choices=("jakarta", "newyork"))
    zn.set_defaults(func=cmd_zone)

    lk2 = sub.add_parser("leak", help="the leak check for one space (or the owner user)")
    lk2.add_argument("--user", type=int, default=0)
    lk2.add_argument("--expected-ip", default="")
    lk2.add_argument("--no-lock", action="store_true", help="do not set always-on + lockdown first")
    lk2.set_defaults(func=cmd_leak)

    lo = sub.add_parser("login", help="sign an account in")
    lo.add_argument("platform", choices=("tiktok", "instagram", "youtube"))
    lo.add_argument("--user", type=int, required=True)
    lo.add_argument("--profile-id", required=True)
    lo.add_argument("--email", default="", help="the login name; Chameleon's assigned email when omitted")
    lo.add_argument("--package", default="", help="the app package; each platform picks its own by default")
    lo.add_argument(
        "--method",
        choices=("auto", "email", "google", "google-signin"),
        default="auto",
        help="TikTok sign-in method (auto checks account record for google-signin, else email + code)",
    )
    lo.add_argument("--code", default="")
    lo.add_argument("--code-file", default="", help="read the 6-digit code from this file when the app asks (it may not exist yet)")
    lo.add_argument("--job", default="")
    lo.add_argument("--keep-space", action="store_true", help="stay in the space when pausing for human input")
    lo.add_argument("--force", action="store_true", help="allow relogin on the same device/space if session was lost (still respects CAPTCHA stop and 2/day cap)")
    lo.set_defaults(func=cmd_login)

    ac = sub.add_parser("account", help="manage Google / TikTok / Instagram / YouTube accounts in a space")
    ac_sub = ac.add_subparsers(dest="account_action", required=True)

    ac_li = ac_sub.add_parser("login", help="log in to an existing account in a space")
    ac_li.add_argument("--app", choices=("tiktok", "instagram", "youtube"), required=True)
    ac_li.add_argument("--user", type=int, required=True)
    ac_li.add_argument("--email", default="")
    ac_li.add_argument("--profile-id", default="")
    ac_li.add_argument("--password-env", default="ROBOT_TEST_PASSWORD")
    ac_li.add_argument("--package", default="")
    ac_li.add_argument(
        "--method",
        choices=("auto", "email", "google", "google-signin"),
        default="auto",
        help="TikTok login method (auto checks account record for google-signin, else email + code)",
    )
    ac_li.add_argument("--code", default="")
    ac_li.add_argument("--code-file", default="")
    ac_li.add_argument("--switch", action="store_true", help="log out first if another account is active")
    ac_li.add_argument("--expected-handle", default="", help="treat matching active @handle as already logged in")
    ac_li.add_argument("--no-ensure-gmail", dest="ensure_gmail", action="store_false", help="skip auto-adding matching Gmail to space")
    ac_li.add_argument("--dry-run", action="store_true")
    ac_li.add_argument("--job", default="")
    ac_li.set_defaults(func=cmd_account, ensure_gmail=True)

    ac_sw = ac_sub.add_parser("switch", help="switch one or all social apps in a space to another account")
    ac_sw.add_argument("--app", choices=("tiktok", "instagram", "youtube", "all"), required=True)
    ac_sw.add_argument("--user", type=int, required=True)
    ac_sw.add_argument("--email", default="")
    ac_sw.add_argument("--profile-id", default="")
    ac_sw.add_argument("--expected-handle", default="")
    ac_sw.add_argument("--password-env", default="ROBOT_TEST_PASSWORD")
    ac_sw.add_argument("--package", default="")
    ac_sw.add_argument(
        "--method",
        choices=("auto", "email", "google", "google-signin"),
        default="auto",
        help="TikTok login method (auto checks account record for google-signin; Instagram keeps email + code)",
    )
    ac_sw.add_argument("--code", default="")
    ac_sw.add_argument("--code-file", default="")
    ac_sw.add_argument("--no-ensure-gmail", dest="ensure_gmail", action="store_false")
    ac_sw.add_argument("--dry-run", action="store_true")
    ac_sw.add_argument("--job", default="")
    ac_sw.set_defaults(func=cmd_account, ensure_gmail=True)

    ac_su = ac_sub.add_parser("signup", help="sign up a new account (or create YouTube channel) in a space")
    ac_su.add_argument("--app", choices=("tiktok", "instagram", "youtube"), required=True)
    ac_su.add_argument("--user", type=int, required=True)
    ac_su.add_argument("--email", default="")
    ac_su.add_argument("--profile-id", default="")
    ac_su.add_argument("--password-env", default="ROBOT_TEST_PASSWORD")
    ac_su.add_argument("--username", default="")
    ac_su.add_argument("--display-name", default="")
    ac_su.add_argument("--birth-year", type=int, default=None)
    ac_su.add_argument("--birth-month", type=int, default=None)
    ac_su.add_argument("--birth-day", type=int, default=None)
    ac_su.add_argument("--use-fallback-phone", action="store_true", help="fill saved fallback phone number if signup hits a phone wall")
    ac_su.add_argument("--package", default="")
    ac_su.add_argument(
        "--method",
        choices=("auto", "email", "google", "google-signin"),
        default="auto",
        help="TikTok signup method (auto checks account record for google-signin, else email + code)",
    )
    ac_su.add_argument("--code", default="")
    ac_su.add_argument("--code-file", default="")
    ac_su.add_argument("--capture-fixtures", action="store_true")
    ac_su.add_argument("--dry-run", action="store_true")
    ac_su.add_argument("--job", default="")
    ac_su.set_defaults(func=cmd_account)

    ac_lo = ac_sub.add_parser("logout", help="log out (or toggle YouTube Incognito) in a space")
    ac_lo.add_argument("--app", choices=("tiktok", "instagram", "youtube"), required=True)
    ac_lo.add_argument("--user", type=int, required=True)
    ac_lo.add_argument("--email", default="")
    ac_lo.add_argument("--package", default="")
    ac_lo.add_argument("--dry-run", action="store_true")
    ac_lo.add_argument("--job", default="")
    ac_lo.set_defaults(func=cmd_account)

    ac_ga = ac_sub.add_parser("google-add", help="add a Google account to a secondary space and prime Gmail")
    ac_ga.add_argument("--user", type=int, required=True)
    ac_ga.add_argument("--email", default="")
    ac_ga.add_argument("--profile-id", default="")
    ac_ga.add_argument("--password-env", default="ROBOT_TEST_PASSWORD")
    ac_ga.add_argument("--code", default="")
    ac_ga.add_argument("--code-file", default="")
    ac_ga.add_argument("--dry-run", action="store_true")
    ac_ga.add_argument("--job", default="")
    ac_ga.set_defaults(func=cmd_account)

    ac_ma = ac_sub.add_parser("make-alias", help="generate a random @devloop.store alias, save it, and link to a brand")
    ac_ma.add_argument("--platform", choices=("tiktok", "instagram", "both"), required=True)
    ac_ma.add_argument("--brand-id", default="")
    ac_ma.add_argument("--brand-name", default="")
    ac_ma.add_argument("--profile-id", default="", help="platform profile id when --platform is tiktok or instagram")
    ac_ma.add_argument("--tiktok-profile-id", default="")
    ac_ma.add_argument("--instagram-profile-id", default="")
    ac_ma.add_argument("--handle", default="")
    ac_ma.add_argument("--notes", default="")
    ac_ma.add_argument("--no-chameleon", action="store_true", help="skip Chameleon HTTP API and link in local registry only")
    ac_ma.set_defaults(func=cmd_account)

    po = sub.add_parser("post", help="post one clip")
    po.add_argument("platform", choices=("tiktok", "instagram", "youtube"))
    po.add_argument("--user", type=int, required=True)
    po.add_argument("--video", type=Path, required=True)
    po.add_argument("--caption", default="")
    po.add_argument("--caption-file", default="", help="read the caption from a UTF-8 file (newlines and emoji)")
    po.add_argument("--hashtags", default="")
    po.add_argument("--length", type=float, default=0.0)
    po.add_argument("--sound", default=None)
    po.add_argument("--sound-required", action="store_true")
    po.add_argument("--package", default="", help="default: trill for user 0, musically otherwise")
    po.add_argument("--upload-id", default="local-test")
    po.add_argument("--expected-ip", default="")
    po.add_argument("--no-leakcheck", dest="leakcheck", action="store_false")
    po.add_argument("--dry-run", action="store_true", help="walk the flow up to the Post button, then stop")
    po.add_argument("--job", default="")
    po.set_defaults(func=cmd_post, leakcheck=True)

    si = sub.add_parser("sitting", help="one brand's sitting (JSON from PLAN section 8.2)")
    si.add_argument("--file", default="", help="the sitting JSON; stdin when omitted")
    si.add_argument("--dry-run", action="store_true", help="walk every post up to its Post button, then stop")
    si.set_defaults(func=cmd_sitting)

    fs = sub.add_parser("flush-space", help="keep a space in front so paused uploads can finish (never presses Post)")
    fs.add_argument("--user", type=int, required=True)
    fs.add_argument("--packages", nargs="*", default=[])
    fs.add_argument("--proxy-id", default="")
    fs.add_argument("--release-file", default="")
    fs.add_argument("--max-minutes", type=float, default=15.0)
    fs.add_argument("--job", default="")
    fs.set_defaults(func=cmd_flush_space)

    wm = sub.add_parser("warmup", help="one account's warmup session (JSON, 00:00-05:00 WIB)")
    wm.add_argument("--file", default="", help="the warmup JSON; stdin when omitted")
    wm.add_argument("--test-mode", action="store_true", help="short session lengths for smoke verification")
    wm.add_argument("--as-day", type=int, default=None, help="run warmup as Day N (allowed ONLY for caps.test_brand=true)")
    wm.add_argument("--sample-feed-niche", action="store_true", help="collect an extra niche sample after a completed warmup")
    wm.set_defaults(func=cmd_warmup)

    sj = sub.add_parser("swap-jobs", help="run queued phone slot swap jobs from ClipMaker bridge (blocked 05:30-10:00 WIB)")
    sj.add_argument("--bridge-url", default="", help="ClipMaker bridge base URL (defaults to CLIPMAKER_BRIDGE_URL)")
    sj.add_argument("--bridge-token", default="", help="ClipMaker bridge bearer token (defaults to CLIPMAKER_BRIDGE_TOKEN)")
    sj.add_argument("--file", default="", help="local swap job JSON file (skips bridge polling)")
    sj.add_argument("--brand", default="", help="run a local slot swap for this brand_id or alias")
    sj.add_argument("--user", type=int, default=None, help="Android user id for --brand (defaults to brand file slot)")
    sj.add_argument("--app", default="all", help="app filter: all, youtube, tiktok, instagram, or comma-separated")
    sj.add_argument("--job-id", default="", help="optional bridge swap job_id filter")
    sj.add_argument("--dry-run", action="store_true", help="walk account switches without submitting or mutating bridge")
    sj.add_argument("--wait-lock", type=float, default=60.0, help="seconds to wait for shared PhoneLock")
    sj.add_argument("--password-env", default="", help="optional fallback env var name for test passwords")
    sj.set_defaults(func=cmd_swap_jobs)

    gc = sub.add_parser("guard-check", help="read-only account guard check for a brand in its Android space")
    gc.add_argument("--brand", required=True, help="brand_id or alias")
    gc.add_argument("--user", type=int, default=None, help="Android user id (defaults to brand file phone_space_user)")
    gc.add_argument("--app", default="all", help="all, tiktok, instagram, youtube, or comma-separated")
    gc.add_argument("--bridge-url", default="", help="ClipMaker bridge base URL")
    gc.add_argument("--bridge-token", default="", help="ClipMaker bridge bearer token")
    gc.set_defaults(func=cmd_guard_check)

    fo = sub.add_parser("flush-outbox", help="send queued phone events from data/bridge_outbox.jsonl to ClipMaker bridge")
    fo.add_argument("--bridge-url", default="", help="ClipMaker bridge base URL")
    fo.add_argument("--bridge-token", default="", help="ClipMaker bridge bearer token")
    fo.set_defaults(func=cmd_flush_outbox)

    bd = sub.add_parser("brand", help="the robot's own brand/space registry")
    bd.add_argument("action", choices=("add", "list"))
    bd.add_argument("--file", default="", help="the brand JSON (stdin when omitted)")
    bd.set_defaults(func=cmd_brands)

    sn = sub.add_parser("setup-next", help="give the next waiting brand a free space")
    sn.add_argument("--space-name", default="")
    sn.set_defaults(func=cmd_setup_next)

    rl = sub.add_parser("release", help="a brand leaves the phone: wipe its space")
    rl.add_argument("--brand", required=True)
    rl.add_argument("--no-wipe", action="store_true", help="only free the registry entry")
    rl.set_defaults(func=cmd_release)

    vw = sub.add_parser("views", help="read a post's views from the phone")
    vw.add_argument("--upload-id", required=True)
    vw.add_argument("--platform", choices=("tiktok", "instagram"), required=True)
    vw.add_argument("--user", type=int, default=0)
    vw.set_defaults(func=cmd_views)

    st = sub.add_parser("status", help="what happened to a job")
    st.add_argument("job")
    st.set_defaults(func=cmd_status)

    sc = sub.add_parser("screen", help="what is on the phone now (for fixing signatures)")
    sc.add_argument("--user", type=int, default=None, help="switch into this user first")
    sc.add_argument("--shot", action="store_true", help="also save a screenshot to data/shots/screen.png")
    sc.add_argument("--save-as", default="", help="also save the elements as a test fixture with this name")
    sc.add_argument("--limit", type=int, default=40)
    sc.add_argument("--no-lock", action="store_true", help="skip taking PhoneLock (caller already holds the lock)")
    sc.add_argument("--keep-space", action="store_true", help="do not switch back to user 0 after --user")
    sc.set_defaults(func=cmd_screen)

    inc = sub.add_parser("incidents", help="what recovery and the posters recorded (reads data/incidents, never the phone)")
    inc.add_argument("--since", default="", help="YYYY-MM-DD (default: the last 7 days)")
    inc.add_argument("--platform", choices=("instagram", "tiktok", "youtube"), default=None)
    inc.add_argument("--json", dest="incidents_json", action="store_true", help="structured JSON on stdout")
    inc.set_defaults(func=cmd_incidents)

    ls = sub.add_parser("leave-space", help="switch back to owner user 0 and stop secondary spaces")
    ls.set_defaults(func=cmd_leave_space)

    kc = sub.add_parser("keyboard-calibrate", help="calibrate stock keyboard coordinates with RapidOCR (zero AdbKeyboard)")
    kc.add_argument("--user", type=int, default=None, help="switch into this user first")
    kc.add_argument("--output", default="", help="output layout JSON path (default: data/keyboard_layout_<model>.json)")
    kc.add_argument("--keep-space", action="store_true", help="do not switch back to user 0 after calibration")
    kc.set_defaults(func=cmd_keyboard_calibrate)

    ct = sub.add_parser("clean-traces", help="kill u2/atx-agent, assert ports 9008/7912 closed, optionally uninstall u2/AdbKeyboard")
    ct.add_argument("--user", type=int, default=None, help="target user id (default: 0)")
    ct.add_argument("--uninstall", action="store_true", help="uninstall com.github.uiautomator* and com.android.adbkeyboard")
    ct.set_defaults(func=cmd_clean_traces)
    return p


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    settings = Settings.load()
    settings.ensure_dirs()
    setup(settings.logs_dir)

    skip_account_guard = args.command == "account" and getattr(args, "account_action", "") == "make-alias"
    if args.command in ("doctor", "health", "provision", "login", "account", "post", "screen", "sitting", "flush-space", "vpn", "zone", "leak", "warmup", "guard-check", "keyboard-calibrate", "clean-traces") and not skip_account_guard:
        if args.command == "warmup" or getattr(args, "warmup", False):
            window_mode = "warmup"
        elif args.command == "guard-check":
            window_mode = "swap"
        elif args.command in ("account", "keyboard-calibrate", "clean-traces") or getattr(args, "account", False):
            window_mode = "account"
        else:
            window_mode = "post"
        try:
            require_window(window_mode)
        except OutsideWindow as exc:
            log.error("%s", exc)
            emit({"t": "error", "reason_code": "outside_window", "reason": str(exc)})
            return EXIT_OUTSIDE

    lock = PhoneLock(fallback=settings.data_dir / "phone.lock")
    needs_lock = args.command in (
        "health", "provision", "login", "account", "post", "screen", "sitting", "flush-space", "vpn", "vpn-check",
        "setup-next", "release", "zone", "leak", "leave-space", "warmup", "guard-check", "views", "keyboard-calibrate", "clean-traces"
    ) and not skip_account_guard
    if args.command in ("screen", "health") and (
        getattr(args, "no_lock", False) or os.environ.get("ROBOTAPP_LOCK_HELD", "").strip().lower() in ("1", "true", "yes")
    ):
        needs_lock = False
    locked = False
    if needs_lock:
        try:
            lock.acquire(wait_s=60)
            locked = True
        except LockHeld as exc:
            log.error("%s", exc)
            emit({"t": "error", "reason_code": "lock_held", "reason": str(exc)})
            return EXIT_LOCKED

    try:
        if locked:
            try:
                write_status(settings.data_dir / "status.json", {"job": args.command, "state": "running", "pid": os.getpid()})
            except OSError as exc:
                log.warning("could not write running status.json: %s", exc)
        return int(args.func(args, settings))
    except (RobotError, ChameleonError, ApkRejected) as exc:
        log.error("%s", exc)
        emit({"t": "error", "reason": str(exc)})
        return EXIT_ERROR
    except OutsideWindow as exc:
        log.error("%s", exc)
        emit({"t": "error", "reason_code": "outside_window", "reason": str(exc)})
        return EXIT_OUTSIDE
    except LockHeld as exc:
        log.error("%s", exc)
        emit({"t": "error", "reason_code": "lock_held", "reason": str(exc)})
        return EXIT_LOCKED
    except Exception as exc:  # noqa: BLE001 - the CLI is the top level: report, never traceback at the user
        log.exception("unexpected error")
        emit({"t": "error", "reason": f"{type(exc).__name__}: {exc}"})
        return EXIT_ERROR
    finally:
        if locked or (needs_lock and lock.held_by_me()):
            try:
                lock.release()
            except Exception as exc:  # noqa: BLE001 - always continue to reset status.json
                log.warning("could not release phone lock: %s", exc)
            try:
                write_status(settings.data_dir / "status.json", {"job": args.command, "state": "idle"})
            except Exception as exc:  # noqa: BLE001 - never mask command exit code
                log.warning("could not write idle status.json: %s", exc)


if __name__ == "__main__":
    raise SystemExit(main())

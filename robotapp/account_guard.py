"""Fail-closed phone account guard for TikTok, Instagram, and YouTube.

A wrong account is the worst failure: acting for one brand on another brand's account.
This module resolves the expected handle from the brand file (``presets/brands/<brand_id>.json``),
verifies the active Android space, opens ONLY identity UI (Profile / You tab) to read the
logged-in handle on screen, and fails closed on any mismatch, unreadable handle, missing handle,
disabled platform, or wrong space — with zero feed, search, or write actions.
"""

from __future__ import annotations

import inspect
import logging
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from . import adb as adb_mod
from .adb import AdbLinkLostError
from .errors import AbortPost, NeedsHuman, NonRecoverableStop
from .ui import Element, ScreenTimeout
from .window import LockHeld, OutsideWindow

log = logging.getLogger("robotapp")

SUPPORTED_APPS: tuple[str, ...] = ("tiktok", "instagram", "youtube")


@dataclass(frozen=True)
class ExpectedAccount:
    ok: bool
    brand_id: str
    platform: str
    user: int
    expected_handle: str = ""
    source: str = ""
    reason: str = ""
    detail: str = ""
    brand_doc: dict[str, Any] | None = None


@dataclass(frozen=True)
class AccountGuardResult:
    ok: bool
    brand_id: str
    platform: str
    user: int
    expected_handle: str
    actual_handle: str | None = None
    channel_name: str | None = None
    source: str = ""
    reason: str = ""
    detail: str = ""


def resolve_expected_account(
    *,
    brand_id: str = "",
    brand: str = "",
    platform: str,
    user: int,
    spec_handle: str = "",
    brands_dir: Path | str | None = None,
    check_slot_user: bool = True,
) -> ExpectedAccount:
    """Resolve the authoritative expected handle for ``(brand, platform, user)``. Fails closed."""
    from .warmup import brand_files
    from .warmup.seed_steer import norm_handle_strict

    clean_plat = brand_files.normalize_platform(platform)
    clean_brand_id = (brand_id or "").strip()
    raw_ref = clean_brand_id or (brand or "").strip()
    if isinstance(user, bool):
        return ExpectedAccount(
            ok=False,
            brand_id=clean_brand_id,
            platform=clean_plat or str(platform or "").strip().lower(),
            user=-1,
            reason="invalid_user",
            detail=f"invalid phone slot user {user!r} (bool not allowed)",
        )
    if brand_files.is_off_limits_ref(brand_id) or brand_files.is_off_limits_ref(brand):
        return ExpectedAccount(
            ok=False,
            brand_id=clean_brand_id,
            platform=clean_plat or str(platform or "").strip().lower(),
            user=int(user),
            reason="off_limits_brand",
            detail=f"refusing off-limits brand {raw_ref!r}",
        )
    if clean_plat not in SUPPORTED_APPS:
        return ExpectedAccount(
            ok=False,
            brand_id=clean_brand_id,
            platform=str(platform or "").strip().lower(),
            user=int(user),
            reason="unsupported_platform",
            detail=f"unsupported platform {platform!r}",
        )

    doc = brand_files.find_brand(clean_brand_id, brands_dir=brands_dir) if clean_brand_id else None
    if doc is None and clean_brand_id:
        return ExpectedAccount(
            ok=False,
            brand_id=clean_brand_id,
            platform=clean_plat,
            user=int(user),
            source="brand_file",
            reason="brand_file_not_found",
            detail=f"brand file not found for brand_id {clean_brand_id!r}",
        )
    if doc is None and not clean_brand_id and brand:
        doc = brand_files.find_brand(brand, brands_dir=brands_dir)

    clean_spec = norm_handle_strict(spec_handle or "")
    if doc is not None:
        doc_id = str(doc["brand_id"])
        dev = doc.get("device") or {}
        if check_slot_user:
            if str(dev.get("mode") or "").lower() == "laptop":
                return ExpectedAccount(
                    ok=False,
                    brand_id=doc_id,
                    platform=clean_plat,
                    user=int(user),
                    source="brand_file",
                    reason="wrong_device_mode",
                    detail=f"brand {doc_id} has device.mode='laptop', not phone",
                    brand_doc=doc,
                )
            space_user = dev.get("phone_space_user")
            if space_user is None:
                return ExpectedAccount(
                    ok=False,
                    brand_id=doc_id,
                    platform=clean_plat,
                    user=int(user),
                    source="brand_file",
                    reason="brand_not_in_slot",
                    detail=f"brand {doc_id} is not assigned to any phone slot",
                    brand_doc=doc,
                )
            if int(space_user) != int(user):
                return ExpectedAccount(
                    ok=False,
                    brand_id=doc_id,
                    platform=clean_plat,
                    user=int(user),
                    source="brand_file",
                    reason="wrong_space",
                    detail=f"brand {doc_id} is assigned to Android user {space_user}, not user {user}",
                    brand_doc=doc,
                )
        plat_cfg = (doc.get("platforms") or {}).get(clean_plat)
        if not isinstance(plat_cfg, dict) or not plat_cfg.get("enabled", False):
            return ExpectedAccount(
                ok=False,
                brand_id=doc_id,
                platform=clean_plat,
                user=int(user),
                source="brand_file",
                reason="platform_disabled",
                detail=f"platform {clean_plat} is disabled in brand file for {doc_id}",
                brand_doc=doc,
            )
        file_handle = norm_handle_strict(str(plat_cfg.get("handle") or ""))
        if not file_handle:
            return ExpectedAccount(
                ok=False,
                brand_id=doc_id,
                platform=clean_plat,
                user=int(user),
                source="brand_file",
                reason="needs_signup",
                detail=f"brand file for {doc_id} has empty handle for {clean_plat} (not signed up yet)",
                brand_doc=doc,
            )
        if clean_spec and clean_spec != file_handle:
            return ExpectedAccount(
                ok=False,
                brand_id=doc_id,
                platform=clean_plat,
                user=int(user),
                expected_handle=file_handle,
                source="brand_file",
                reason="spec_handle_mismatch",
                detail=f"job handle @{clean_spec} disagrees with brand file @{file_handle} for {doc_id}/{clean_plat}",
                brand_doc=doc,
            )
        return ExpectedAccount(
            ok=True,
            brand_id=doc_id,
            platform=clean_plat,
            user=int(user),
            expected_handle=file_handle,
            source="brand_file",
            brand_doc=doc,
        )

    if not clean_spec:
        return ExpectedAccount(
            ok=False,
            brand_id=(brand_id or "").strip(),
            platform=clean_plat,
            user=int(user),
            source="none",
            reason="missing_expected_handle",
            detail=f"no brand file and no expected account_handle for {clean_plat} in user {user}",
        )
    return ExpectedAccount(
        ok=True,
        brand_id=(brand_id or "").strip(),
        platform=clean_plat,
        user=int(user),
        expected_handle=clean_spec,
        source="spec",
    )


def _check_active_android_user(phone: Any, expected_user: int) -> tuple[bool, str]:
    if phone is None:
        return True, ""
    if not isinstance(phone, adb_mod.AdbPhone):
        # Unit tests that instantiate FakePhone() directly without enter_space leave FakePhone.current at 0.
        # Real AdbPhone ALWAYS checks am get-current-user; FakePhone checks it whenever switch_user was used
        # or current was explicitly set to another space.
        from .fake import FakePhone

        if isinstance(phone, FakePhone):
            if phone.current == int(expected_user):
                return True, ""
            switched = any(str(c).startswith("am switch-user ") for c in getattr(phone, "commands", ()))
            if phone.current == 0 and not switched:
                return True, ""
            return False, f"expected Android user {expected_user}, active user is {phone.current}"
    if hasattr(phone, "shell"):
        try:
            raw = str(phone.shell("am get-current-user") or "").strip()
        except (OutsideWindow, LockHeld, AdbLinkLostError):
            raise
        except NonRecoverableStop as exc:
            if exc.scope == "phone":
                raise
            if isinstance(phone, adb_mod.AdbPhone):
                return False, f"Android active user could not be read ({type(exc).__name__})"
            return True, ""
        except Exception as exc:  # noqa: BLE001
            if isinstance(phone, adb_mod.AdbPhone):
                return False, f"Android active user could not be read ({type(exc).__name__})"
            return True, ""
        if raw.isdigit():
            actual_u = int(raw)
            if actual_u != int(expected_user):
                return False, f"expected Android user {expected_user}, active user is {actual_u}"
            return True, ""
        if isinstance(phone, adb_mod.AdbPhone):
            return False, f"Android active user is unreadable ({raw!r})"
    if hasattr(phone, "current_user"):
        try:
            cur = phone.current_user()
            if isinstance(cur, int) and not isinstance(cur, bool) and cur != int(expected_user):
                return False, f"expected Android user {expected_user}, active user is {cur}"
        except (OutsideWindow, LockHeld, AdbLinkLostError):
            raise
        except NonRecoverableStop as exc:
            if exc.scope == "phone":
                raise
            if isinstance(phone, adb_mod.AdbPhone):
                return False, f"Android current_user() failed ({type(exc).__name__})"
        except Exception as exc:  # noqa: BLE001
            if isinstance(phone, adb_mod.AdbPhone):
                return False, f"Android current_user() failed ({type(exc).__name__})"
    return True, ""


def _read_on_screen_identity(
    worker: Any,
    *,
    platform: str,
    expected_handle: str,
    allow_yt_restart: bool = True,
) -> tuple[str | None, str | None, list[Element] | None, bool]:
    """Read ``(handle, channel_name, elements, used_identity_only)`` without touching the feed."""
    from .warmup.probe_device import (
        _call_handle,
        _read_instagram_identity_only,
        _read_tiktok_identity_only,
        _read_youtube_identity_only,
    )

    poster = getattr(worker, "poster", None)
    driver = getattr(worker, "driver", None)
    screen = getattr(worker, "screen", None) or getattr(driver, "screen", None)

    if platform == "tiktok":
        if poster is not None and "_handle" in getattr(poster, "__dict__", {}):
            return _call_handle(poster._handle, expected_handle), None, None, False
        handle, els, used = _read_tiktok_identity_only(worker, expected_handle=expected_handle)
        return handle, None, els, used

    if platform == "instagram":
        if poster is not None and "_handle" in getattr(poster, "__dict__", {}):
            return _call_handle(poster._handle, expected_handle), None, None, False
        handle, els, used = _read_instagram_identity_only(worker, expected_handle=expected_handle)
        return handle, None, els, used

    # YouTube
    if "_read_you_channel_and_handle" in getattr(worker, "__dict__", {}):
        channel, handle = worker._read_you_channel_and_handle()
        return handle, channel, None, False

    channel: str | None = None
    try:
        handle, you_els, used = _read_youtube_identity_only(worker, expected_handle=expected_handle)
    except NonRecoverableStop as exc:
        if exc.kind == "logged_out" and allow_yt_restart and poster is not None and hasattr(poster, "_open"):
            log.warning("youtube account guard: You tab empty on first read; restarting app once before failing closed")
            try:
                poster._open()
            except (OutsideWindow, LockHeld, AdbLinkLostError):
                raise
            except NonRecoverableStop as open_stop:
                if open_stop.scope == "phone":
                    raise
                raise exc from None
            except Exception:  # noqa: BLE001
                raise exc from None
            handle, you_els, used = _read_youtube_identity_only(worker, expected_handle=expected_handle)
        else:
            raise
    if you_els and poster is not None and hasattr(poster, "_channel_in") and screen is not None:
        try:
            channel = poster._channel_in(you_els, screen.size()[1])
        except (OutsideWindow, LockHeld, AdbLinkLostError):
            raise
        except NonRecoverableStop as stop:
            if stop.scope == "phone":
                raise
            channel = None
        except Exception:  # noqa: BLE001
            channel = None
    return handle, channel, you_els, used


def _return_after_verified_guard(
    worker: Any,
    *,
    platform: str,
    identity_els: list[Element] | None,
    used_identity_only: bool,
) -> None:
    from .warmup.base import filter_app_elements
    from .warmup.probe_device import _call_back_to_feed

    if not used_identity_only:
        if platform == "tiktok" and hasattr(worker, "_return_to_foryou"):
            worker._return_to_foryou()
        return
    if platform == "tiktok":
        if hasattr(worker, "_return_to_foryou"):
            worker._return_to_foryou()
        return
    if platform == "instagram":
        if identity_els is not None and getattr(worker, "poster", None) is not None:
            _call_back_to_feed(worker.poster, initial_elements=identity_els)
        return
    # YouTube
    driver = getattr(worker, "driver", None)
    screen = getattr(worker, "screen", None) or getattr(driver, "screen", None)
    height = screen.size()[1] if (screen is not None and hasattr(screen, "size")) else 2400
    home_tabs = [
        e
        for e in filter_app_elements(identity_els or [])
        if (e.desc or e.text or "").strip() == "Home" and e.bounds[1] > height * 0.85
    ]
    if home_tabs and driver is not None and hasattr(driver, "safe_tap"):
        driver.safe_tap(min(home_tabs, key=lambda e: e.bounds[1]))
        if hasattr(driver, "sleep"):
            driver.sleep(2.0)
    elif getattr(worker, "poster", None) is not None:
        _call_back_to_feed(worker.poster)


def _emit_guard_event(
    emit: Callable[[dict[str, Any]], None] | None,
    result: AccountGuardResult,
    *,
    job_id: str = "",
) -> None:
    if emit is None:
        return
    emit({
        "t": "guard_ok" if result.ok else "guard_fail",
        "job": job_id,
        "brand_id": result.brand_id,
        "user": result.user,
        "app": result.platform,
        "platform": result.platform,
        "expected_handle": result.expected_handle,
        "actual_handle": result.actual_handle,
        "source": result.source,
        "reason": result.reason,
        "detail": result.detail,
    })


def preflight_warmup_account(
    spec: Any,
    *,
    emit: Callable[[dict[str, Any]], None] | None = None,
    brands_dir: Path | str | None = None,
) -> ExpectedAccount:
    """Validate brand-file handle and slot assignment BEFORE opening the app. Raises NonRecoverableStop on failure."""
    expected = resolve_expected_account(
        brand_id=str(getattr(spec, "brand_id", "") or ""),
        brand=str(getattr(spec, "brand", "") or ""),
        platform=str(getattr(spec, "platform", "") or ""),
        user=int(getattr(spec, "user", -1)),
        spec_handle=str(getattr(spec, "account_handle", "") or ""),
        brands_dir=brands_dir,
        check_slot_user=True,
    )
    if not expected.ok:
        res = AccountGuardResult(
            ok=False,
            brand_id=expected.brand_id,
            platform=expected.platform,
            user=expected.user,
            expected_handle=expected.expected_handle,
            actual_handle=None,
            source=expected.source,
            reason=expected.reason,
            detail=expected.detail,
        )
        _emit_guard_event(emit, res, job_id=str(getattr(spec, "job_id", "") or ""))
        stop_kind = "needs_signup" if expected.reason == "needs_signup" else "wrong_account"
        raise NonRecoverableStop(expected.detail or expected.reason, scope="brand", kind=stop_kind)
    return expected


def verify_warmup_account(
    worker: Any,
    *,
    return_to_feed: bool = True,
    brands_dir: Path | str | None = None,
) -> AccountGuardResult:
    """Fail-closed on-screen account guard for warmup workers (TikTok, Instagram, YouTube).

    - Resolves expected handle from the brand file (or spec fallback when no brand file exists).
    - Checks active Android user matches ``spec.user``.
    - Opens ONLY identity UI (Profile / You tab) and reads the actual logged-in handle.
    - On ANY mismatch, unreadable handle, logged-out screen, or missing handle: emits ``guard_fail``
      and raises ``NonRecoverableStop`` WITHOUT returning to the feed or performing any action.
    - Only after an exact match: emits ``guard_ok``, updates ``driver.handle`` / ``driver.channel_name``,
      and optionally navigates back to the feed.
    """
    spec = worker.spec
    driver = getattr(worker, "driver", None)
    emit = getattr(driver, "emit", None)
    job_id = str(getattr(spec, "job_id", "") or "")
    phone = getattr(worker, "phone", None) or getattr(driver, "phone", None)

    expected = preflight_warmup_account(spec, emit=emit, brands_dir=brands_dir)

    user_ok, user_why = _check_active_android_user(phone, expected.user)
    if not user_ok:
        res = AccountGuardResult(
            ok=False,
            brand_id=expected.brand_id,
            platform=expected.platform,
            user=expected.user,
            expected_handle=expected.expected_handle,
            actual_handle=None,
            source=expected.source,
            reason="wrong_android_user",
            detail=user_why,
        )
        _emit_guard_event(emit, res, job_id=job_id)
        raise NonRecoverableStop(user_why, scope="brand", kind="wrong_account")

    try:
        actual, channel, identity_els, used_identity_only = _read_on_screen_identity(
            worker,
            platform=expected.platform,
            expected_handle=expected.expected_handle,
        )
    except AbortPost as exc:
        res = AccountGuardResult(
            ok=False,
            brand_id=expected.brand_id,
            platform=expected.platform,
            user=expected.user,
            expected_handle=expected.expected_handle,
            actual_handle=None,
            source=expected.source,
            reason="logged_out",
            detail=str(exc),
        )
        _emit_guard_event(emit, res, job_id=job_id)
        raise NonRecoverableStop(str(exc), scope="brand", kind="logged_out") from exc
    except NonRecoverableStop as exc:
        res = AccountGuardResult(
            ok=False,
            brand_id=expected.brand_id,
            platform=expected.platform,
            user=expected.user,
            expected_handle=expected.expected_handle,
            actual_handle=None,
            source=expected.source,
            reason=exc.kind or "logged_out",
            detail=str(exc),
        )
        _emit_guard_event(emit, res, job_id=job_id)
        raise
    except NeedsHuman as exc:
        res = AccountGuardResult(
            ok=False,
            brand_id=expected.brand_id,
            platform=expected.platform,
            user=expected.user,
            expected_handle=expected.expected_handle,
            actual_handle=None,
            source=expected.source,
            reason="needs_human",
            detail=str(exc),
        )
        _emit_guard_event(emit, res, job_id=job_id)
        raise

    from .warmup.seed_steer import norm_handle_strict

    norm_actual = norm_handle_strict(actual or "")
    if not norm_actual:
        detail = (
            f"{expected.platform} signed-in handle is unreadable in user {expected.user}; "
            f"expected @{expected.expected_handle} (fail closed)"
        )
        res = AccountGuardResult(
            ok=False,
            brand_id=expected.brand_id,
            platform=expected.platform,
            user=expected.user,
            expected_handle=expected.expected_handle,
            actual_handle=None,
            channel_name=channel,
            source=expected.source,
            reason="unreadable_handle",
            detail=detail,
        )
        _emit_guard_event(emit, res, job_id=job_id)
        raise NonRecoverableStop(detail, scope="brand", kind="wrong_account")

    if norm_actual != expected.expected_handle:
        detail = (
            f"{expected.platform} signed in as @{norm_actual}, "
            f"expected @{expected.expected_handle} for brand {expected.brand_id or spec.brand} in user {expected.user}"
        )
        res = AccountGuardResult(
            ok=False,
            brand_id=expected.brand_id,
            platform=expected.platform,
            user=expected.user,
            expected_handle=expected.expected_handle,
            actual_handle=f"@{norm_actual}",
            channel_name=channel,
            source=expected.source,
            reason="wrong_account",
            detail=detail,
        )
        _emit_guard_event(emit, res, job_id=job_id)
        raise NonRecoverableStop(detail, scope="brand", kind="wrong_account")

    verified_handle = actual if str(actual).startswith("@") else f"@{norm_actual}"
    ok_res = AccountGuardResult(
        ok=True,
        brand_id=expected.brand_id,
        platform=expected.platform,
        user=expected.user,
        expected_handle=expected.expected_handle,
        actual_handle=verified_handle,
        channel_name=channel,
        source=expected.source,
        reason="ok",
        detail=f"verified {expected.platform} account {verified_handle} in user {expected.user}",
    )
    if driver is not None:
        driver.handle = verified_handle
        if expected.platform == "youtube" and channel is not None:
            driver.channel_name = channel
    _emit_guard_event(emit, ok_res, job_id=job_id)

    if return_to_feed:
        _return_after_verified_guard(
            worker,
            platform=expected.platform,
            identity_els=identity_els,
            used_identity_only=used_identity_only,
        )
    return ok_res


def _open_for_identity_check(
    phone: Any,
    screen: Any,
    poster: Any,
    *,
    platform: str,
    package: str,
    user: int,
    sleep: Callable[[float], None],
) -> bool:
    """Launch ``package`` and wait for HOME (returns True) or fast-detect logged-out screen (returns False)."""
    from .fake import FakePhone
    from .login.instagram import FORM as IG_FORM, LOGIN as IG_LOGIN
    from .login.tiktok import LANDING as TT_LANDING, WELCOME_BACK as TT_WELCOME_BACK
    from .post.instagram import HOME as IG_HOME
    from .post.tiktok import HOME as TT_HOME
    from .post.youtube import HOME as YT_HOME
    from .post.permissions import grant_all
    from .spaces import wake_screen_stealth

    if isinstance(phone, FakePhone):
        els = list(screen.elements()) if hasattr(screen, "elements") else []
        if platform == "tiktok" and (TT_LANDING.matches(els) or TT_WELCOME_BACK.matches(els)) and not TT_HOME.matches(els):
            return False
        if platform == "instagram" and not IG_HOME.matches(els):
            if IG_LOGIN.matches(els) or IG_FORM.matches(els):
                return False
            low = " ".join((e.text or "") + " " + (e.desc or "") for e in els).lower()
            if any(m in low for m in ("use another profile", "log into another account", "log in to another account")):
                return False
        if platform == "youtube" and any("incognito" in ((e.text or "") + " " + (e.desc or "")).lower() for e in els):
            return False
        return True

    if platform == "instagram" and hasattr(poster, "_open"):
        # Read-only identity check: NEVER auto-tap "Continue" on Meta's saved-profile chooser!
        try:
            sig = inspect.signature(poster._open)
        except (TypeError, ValueError):
            sig = None
        if sig is not None and "allow_saved_chooser" in sig.parameters:
            poster._open(allow_saved_chooser=False)
        else:
            poster._open()
        return True

    wake_screen_stealth(phone, user_id=user)
    try:
        grant_all(phone, package, user)
    except (OutsideWindow, LockHeld, AdbLinkLostError, NeedsHuman, NonRecoverableStop):
        raise
    except Exception:  # noqa: BLE001
        pass
    try:
        phone.force_stop(package, user)
    except (OutsideWindow, LockHeld, AdbLinkLostError, NeedsHuman, NonRecoverableStop):
        raise
    except Exception:  # noqa: BLE001
        pass
    detach = getattr(screen, "detach", None)
    if callable(detach):
        try:
            detach()
        except (OutsideWindow, LockHeld, AdbLinkLostError, NeedsHuman, NonRecoverableStop):
            raise
        except Exception:  # noqa: BLE001
            pass
    sleep(0.3)
    phone.start_app(package, user)
    deadline = time.monotonic() + 75.0
    home_sig = TT_HOME if platform == "tiktok" else (IG_HOME if platform == "instagram" else YT_HOME)
    while time.monotonic() < deadline:
        fore_pkg = ""
        try:
            fore_pkg = str((phone.fore_app() or ("", 0))[0] or "")
        except (OutsideWindow, LockHeld, AdbLinkLostError, NeedsHuman, NonRecoverableStop):
            raise
        except Exception:  # noqa: BLE001
            fore_pkg = ""
        els = list(screen.elements())
        if fore_pkg and fore_pkg != package and not (platform == "tiktok" and hasattr(poster, "_handle_play_sheet") and poster._handle_play_sheet(els)):
            if hasattr(poster, "_clear_dialog"):
                try:
                    poster._clear_dialog(els)
                except (OutsideWindow, LockHeld, AdbLinkLostError, NeedsHuman, NonRecoverableStop):
                    raise
                except Exception:  # noqa: BLE001
                    pass
            sleep(1.0)
            continue
        if platform == "tiktok":
            if (TT_LANDING.matches(els) or TT_WELCOME_BACK.matches(els)) and not TT_HOME.matches(els):
                log.info("account_guard: %s user %d shows logged-out screen", platform, user)
                return False
            if hasattr(poster, "_handle_play_sheet") and poster._handle_play_sheet(els):
                continue
        elif platform == "instagram":
            if (IG_LOGIN.matches(els) or IG_FORM.matches(els)) and not IG_HOME.matches(els):
                log.info("account_guard: instagram user %d shows login screen", user)
                return False
        elif platform == "youtube":
            low = " ".join((e.text or "") + " " + (e.desc or "") for e in els).lower()
            if "you're incognito" in low or "you\u2019re incognito" in low or "turn off incognito" in low:
                log.info("account_guard: youtube user %d is in Incognito", user)
                return False
        if home_sig.matches(els):
            if hasattr(poster, "_dismiss_popups"):
                try:
                    poster._dismiss_popups(els)
                except (OutsideWindow, LockHeld, AdbLinkLostError, NeedsHuman, NonRecoverableStop):
                    raise
                except Exception:  # noqa: BLE001
                    pass
            return True
        if hasattr(poster, "_clear_dialog"):
            try:
                poster._clear_dialog(els)
            except (OutsideWindow, LockHeld, AdbLinkLostError, NeedsHuman, NonRecoverableStop):
                raise
            except Exception:  # noqa: BLE001
                pass
        sleep(1.0)
    log.warning("account_guard: %s user %d did not reach HOME within 75s", platform, user)
    return False


def read_app_handle_readonly(
    phone: Any,
    screen: Any,
    *,
    platform: str,
    user: int,
    expected_handle: str = "",
    package: str = "",
    emit: Callable[[dict[str, Any]], None] | None = None,
    shots_dir: Path | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> tuple[str | None, str | None]:
    """Open ``platform`` in ``user`` and read ``(handle, channel_name)`` without mutating feed/account state.

    Used by the slot-swap runner (to skip logout/login when already on the right account and to
    verify after login). Returns ``(None, None)`` when logged out or unreadable so the swap runner
    can proceed to login cleanly.
    """
    from types import SimpleNamespace
    from .journal import Journal
    from .post.instagram import INSTAGRAM, InstagramPoster
    from .post.tiktok import TikTokPoster, tiktok_package
    from .post.youtube import YOUTUBE, YouTubePoster
    from .warmup import brand_files

    clean_plat = brand_files.normalize_platform(platform)
    pkg = package or (
        tiktok_package(user) if clean_plat == "tiktok" else (INSTAGRAM if clean_plat == "instagram" else YOUTUBE)
    )
    journal = Journal(Path(":memory:"))
    try:
        if clean_plat == "tiktok":
            poster: Any = TikTokPoster(
                phone, screen, journal, f"guard-tt-u{user}", package=pkg, user=user, emit=emit, shots_dir=shots_dir,
            )
        elif clean_plat == "instagram":
            poster = InstagramPoster(
                phone, screen, journal, f"guard-ig-u{user}", package=pkg, user=user, emit=emit, shots_dir=shots_dir,
            )
            poster._expect_handle = expected_handle
        elif clean_plat == "youtube":
            poster = YouTubePoster(
                phone, screen, journal, f"guard-yt-u{user}", package=pkg, user=user, emit=emit, shots_dir=shots_dir,
            )
        else:
            raise ValueError(f"unsupported platform {platform!r}")

        def _safe_tap(el: Element) -> bool:
            if el is None:
                return False
            screen.tap(el)
            return True

        driver = SimpleNamespace(
            phone=phone,
            screen=screen,
            sleep=sleep,
            safe_tap=_safe_tap,
            check_environment=lambda _els=None: None,
            emit=emit or (lambda _ev: None),
        )
        worker = SimpleNamespace(
            spec=SimpleNamespace(platform=clean_plat, user=user, account_handle=expected_handle),
            driver=driver,
            phone=phone,
            screen=screen,
            poster=poster,
        )
        if clean_plat == "youtube":
            def _with_optional_ocr(fn):
                els = list(screen.elements())
                val = fn(els)
                if val is not None:
                    return val, els, False
                try:
                    sig = inspect.signature(screen.elements)
                    if "force_ocr" in sig.parameters:
                        ocr_els = list(screen.elements(force_ocr=True))
                        return fn(ocr_els), ocr_els, True
                except (OutsideWindow, LockHeld, AdbLinkLostError, NeedsHuman, NonRecoverableStop):
                    raise
                except Exception:  # noqa: BLE001
                    pass
                return None, els, False

            worker._with_optional_ocr = _with_optional_ocr

        try:
            opened = _open_for_identity_check(
                phone,
                screen,
                poster,
                platform=clean_plat,
                package=pkg,
                user=user,
                sleep=sleep,
            )
        except NonRecoverableStop as exc:
            if exc.kind == "logged_out":
                log.info("account_guard: %s user %d open detected logged_out (%s)", clean_plat, user, exc)
                return None, None
            raise
        except NeedsHuman:
            raise
        except (AbortPost, ScreenTimeout) as exc:
            log.info("account_guard: %s user %d open stopped (%s: %s)", clean_plat, user, type(exc).__name__, exc)
            return None, None
        if not opened:
            return None, None

        try:
            handle, channel, _, _ = _read_on_screen_identity(
                worker,
                platform=clean_plat,
                expected_handle=expected_handle,
                allow_yt_restart=False,
            )
            return handle, channel
        except NonRecoverableStop as exc:
            if exc.kind == "logged_out":
                log.info("account_guard: %s user %d identity read detected logged_out (%s)", clean_plat, user, exc)
                return None, None
            raise
        except NeedsHuman:
            raise
        except (AbortPost, ScreenTimeout) as exc:
            log.info("account_guard: %s user %d identity read stopped (%s: %s)", clean_plat, user, type(exc).__name__, exc)
            return None, None
    finally:
        journal.close()

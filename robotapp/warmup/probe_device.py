"""Strict pinned-USB device guard and identity-first account check for NSF2 build probes.

This module is opt-in and does not mutate global ADB, Reconnector, or poster state.
Stock `AdbPhone`, `Reconnector`, and non-build-probe paths stay untouched.

Implicit feed screen note for `poster._open()`:
- Launching Instagram, TikTok, or YouTube via `am start` automatically displays the app's
  initial landing screen (Home feed on IG/YT, For You on TT). That initial display cannot
  be avoided by Android app launch.
- `InstagramPoster._open()` may tap the `Home` nav tab (at most twice) to settle on `HOME`,
  and all three `_open()` methods dismiss startup blockers/popups, but none swipe or
  interact with feed content.
- `verify_probe_account()` therefore runs immediately after `poster._open()` and opens ONLY
  User 11 identity UI (Profile / You tab) to verify the exact expected handle BEFORE any
  voluntary feed navigation (`_return_to_foryou`, `_back_to_feed`, Home tab tap, search,
  swipe, or write).
"""

from __future__ import annotations

import inspect
import logging
import re
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable

from .. import adb as adb_mod
from ..adb import ADB_TIMEOUT, LINK_DEAD_LIMIT_S, AdbPhone
from ..errors import NeedsHuman, NonRecoverableStop
from ..reconnect import _is_forbidden_model, is_wifi_serial
from ..ui import Element, ScreenTimeout, wait_for
from .base import SessionCutoff, filter_app_elements
from .seed_steer import norm_handle_strict

log = logging.getLogger("robotapp")

PINNED_USB_SERIAL = "0953925324001286"
PINNED_MODEL = "Infinix_X6815D"
PINNED_USER = 11
_MDNS_USB_RE = re.compile(r"^adb-([A-Za-z0-9]+)-")
_DESTRUCTIVE_SHELL_RE = re.compile(r"(?:^|[;&|\s])pm\s+(?:clear|uninstall)\b", re.I)
PINNED_HANDLES = {
    "instagram": "horalixscripts8",
    "tiktok": "vtubersclips70",
    "youtube": "vtubersclips90",
}

POSTER_OPEN_IMPLICIT_FEED_NOTES = {
    "instagram": (
        "Auto-displays Home feed on cold launch and may tap Home nav up to twice to reach HOME; "
        "does not swipe or open feed content. Verify exact handle on Profile before _back_to_feed()."
    ),
    "tiktok": (
        "Auto-displays For You feed on cold launch (Android launcher default); does not swipe or "
        "interact with feed content. Verify exact handle on Profile before _return_to_foryou()."
    ),
    "youtube": (
        "Auto-displays Home feed on cold launch; does not swipe or open feed content. "
        "Verify exact handle on You tab before tapping Home or _back_to_feed()."
    ),
}


@dataclass(frozen=True)
class AdbDeviceRow:
    """One parsed row from `adb devices -l`, preserving duplicates and conflicting tokens."""

    serial: str
    state: str
    model: str
    meta: dict[str, str]
    has_conflicting_model: bool = False
    has_forbidden_token: bool = False
    raw_line: str = ""


def _has_forbidden_identity_token(value: str) -> bool:
    low = (value or "").strip().lower()
    if not low:
        return False
    return (
        _is_forbidden_model(low)
        or low.startswith(("sm_", "sm-", "model:sm_", "model:sm-"))
    )


def parse_devices_long_rows(inventory: str) -> list[AdbDeviceRow]:
    """Parse `adb devices -l` into a list of rows without collapsing duplicate serials."""
    rows: list[AdbDeviceRow] = []
    for raw_line in (inventory or "").splitlines():
        stripped = raw_line.strip()
        if (
            not stripped
            or stripped.startswith("List of")
            or stripped.startswith("*")
        ):
            continue
        parts = stripped.split()
        if len(parts) < 2:
            continue
        serial, state = parts[0], parts[1]
        meta: dict[str, str] = {"state": state}
        models: list[str] = []
        forbidden = _has_forbidden_identity_token(serial)
        for tok in parts[2:]:
            if ":" in tok:
                key, _, val = tok.partition(":")
                k = key.strip()
                v = val.strip()
                if k == "model":
                    models.append(v)
                meta[k] = v
                if _has_forbidden_identity_token(v) or _has_forbidden_identity_token(tok):
                    forbidden = True
            elif _has_forbidden_identity_token(tok):
                forbidden = True
        model = models[0] if models else ""
        conflicting_model = len(set(models)) > 1
        rows.append(
            AdbDeviceRow(
                serial=serial,
                state=state,
                model=model,
                meta=meta,
                has_conflicting_model=conflicting_model,
                has_forbidden_token=forbidden,
                raw_line=stripped,
            )
        )
    return rows


def _validate_pin_spec(pinned_serial: str, pinned_model: str) -> tuple[str, str]:
    serial = (pinned_serial or "").strip()
    model = (pinned_model or "").strip()
    if not serial or is_wifi_serial(serial) or _has_forbidden_identity_token(serial):
        raise SessionCutoff("device_guard", f"invalid pinned USB serial: {serial!r}")
    if not model or _is_forbidden_model(model):
        raise SessionCutoff("device_guard", f"invalid pinned device model: {model!r}")
    return serial, model


def select_pinned_usb_serial(
    inventory: str,
    *,
    pinned_serial: str = PINNED_USB_SERIAL,
    pinned_model: str = PINNED_MODEL,
) -> str:
    """Accept ONLY an unambiguous `adb devices -l` USB row for the exact pinned serial and model.

    Unrelated rows (other USB devices, wireless transports, or foreign phones) are ignored without
    ever being contacted as long as the exact pinned USB row is uniquely present and unambiguous.
    Fail closed on empty inventory, missing exact USB row (wireless-only, alias-only, foreign-only),
    duplicate/conflicting rows for the pinned serial, contradictory alias identity, forbidden tokens,
    missing/wrong model metadata, or non-`device` state.
    """
    want_serial, want_model = _validate_pin_spec(pinned_serial, pinned_model)
    rows = parse_devices_long_rows(inventory)
    if not rows:
        raise SessionCutoff(
            "device_guard",
            f"no connected ADB device; strict build probe requires USB {want_serial} ({want_model})",
        )

    for row in rows:
        alias = _MDNS_USB_RE.match(row.serial)
        if alias and alias.group(1) == want_serial:
            if (
                row.has_forbidden_token
                or row.has_conflicting_model
                or (row.model and row.model != want_model)
            ):
                raise SessionCutoff(
                    "device_guard",
                    f"contradictory ADB identity for pinned USB {want_serial}: {row.serial!r} ({row.model or 'unknown'})",
                )

    matching = [row for row in rows if row.serial == want_serial]
    if not matching:
        for row in rows:
            if row.has_forbidden_token or _is_forbidden_model(row.model):
                raise SessionCutoff(
                    "device_guard",
                    f"forbidden foreign device {row.serial!r} ({row.model or 'unknown'}) rejected",
                )
        for row in rows:
            if is_wifi_serial(row.serial):
                raise SessionCutoff(
                    "device_guard",
                    f"wireless ADB transport {row.serial!r} rejected for strict build probe",
                )
        raise SessionCutoff(
            "device_guard",
            f"foreign USB device {rows[0].serial!r} rejected; strict build probe requires {want_serial}",
        )

    if len(matching) != 1:
        raise SessionCutoff(
            "device_guard",
            f"conflicting ADB rows ({len(matching)}) for pinned USB {want_serial}",
        )

    row = matching[0]
    if is_wifi_serial(row.serial):
        raise SessionCutoff(
            "device_guard",
            f"wireless ADB transport {row.serial!r} rejected for strict build probe",
        )
    if row.has_forbidden_token or _is_forbidden_model(row.model):
        raise SessionCutoff(
            "device_guard",
            f"forbidden foreign device {row.serial!r} ({row.model or 'unknown'}) rejected",
        )
    if row.state != "device":
        raise SessionCutoff(
            "device_guard",
            f"pinned USB {want_serial} is in state {row.state!r}, expected 'device'",
        )
    if row.has_conflicting_model or row.model != want_model:
        raise SessionCutoff(
            "device_guard",
            f"pinned USB {want_serial} model {row.model!r} does not match {want_model!r}",
        )
    return want_serial


def discover_pinned_usb_serial(
    adb: Path,
    *,
    pinned_serial: str = PINNED_USB_SERIAL,
    pinned_model: str = PINNED_MODEL,
    timeout: float = 10.0,
) -> str:
    """Query `adb devices -l` only (never cache, connect, mDNS, or LAN scan) and validate pin."""
    want_serial, want_model = _validate_pin_spec(pinned_serial, pinned_model)
    try:
        done = adb_mod.subprocess.run(
            [str(adb), "devices", "-l"],
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except (subprocess.SubprocessError, OSError) as exc:
        raise SessionCutoff("device_guard", f"adb devices -l failed: {type(exc).__name__}") from exc
    if done.returncode != 0:
        raise SessionCutoff("device_guard", f"adb devices -l exited {done.returncode}")
    return select_pinned_usb_serial(
        done.stdout or "",
        pinned_serial=want_serial,
        pinned_model=want_model,
    )


class PinnedUsbAdbPhone(AdbPhone):
    """Opt-in `AdbPhone` subclass strictly pinned to one USB serial and exact model.

    Guarantees:
    - Never reads or writes `transports.json` (`transport_cache` is always `None`).
    - Never runs Wi-Fi sync (`sync_wifi_if_needed` is disabled).
    - Never switches to wireless, mDNS, LAN `:5555`, or another USB device.
    - Retries on link loss ONLY after `adb devices -l` confirms the exact same USB serial
      and exact same model with zero wireless/foreign/conflicting rows; otherwise fails closed.
    """

    def __init__(
        self,
        adb: Path,
        serial: str,
        guard=None,
        *,
        pinned_serial: str = PINNED_USB_SERIAL,
        pinned_model: str = PINNED_MODEL,
        usb_serial: str = "",
        configured_serial: str = "",
        expected_model: str = "",
        transports: Iterable[str] = (),
        transport_cache: Path | None = None,
        link_dead_limit_s: float = LINK_DEAD_LIMIT_S,
        clock=time.monotonic,
        sleep=time.sleep,
        adb_host: str = adb_mod.DEFAULT_ADB_HOST,
        adb_port: int | None = None,
        persistent_socket: bool = False,
        relink_poll_s: float = 0.5,
        relink_max_attempts: int = 4,
    ) -> None:
        want_serial, want_model = _validate_pin_spec(pinned_serial, pinned_model)
        clean_serial = (serial or "").strip()
        if clean_serial != want_serial or is_wifi_serial(clean_serial):
            raise SessionCutoff(
                "device_guard",
                f"pinned USB phone requires serial {want_serial!r}, got {clean_serial!r}",
            )
        if usb_serial and usb_serial.strip() != want_serial:
            raise SessionCutoff(
                "device_guard",
                f"pinned USB phone rejected mismatched usb_serial {usb_serial!r}",
            )
        if configured_serial and configured_serial.strip() != want_serial:
            raise SessionCutoff(
                "device_guard",
                f"pinned USB phone rejected configured_serial {configured_serial!r}",
            )
        if expected_model and expected_model.strip() != want_model:
            raise SessionCutoff(
                "device_guard",
                f"pinned USB phone requires model {want_model!r}, got {expected_model!r}",
            )
        if transport_cache is not None:
            raise SessionCutoff(
                "device_guard",
                "pinned USB phone forbids transport_cache / cached serial inference",
            )
        for cand in transports:
            c = (cand or "").strip()
            if c and c != want_serial:
                raise SessionCutoff(
                    "device_guard",
                    f"pinned USB phone rejected extra transport {c!r}",
                )

        self.pinned_serial = want_serial
        self.pinned_model = want_model
        self._relink_poll_s = max(0.05, float(relink_poll_s))
        self._relink_max_attempts = max(1, int(relink_max_attempts))

        super().__init__(
            adb,
            want_serial,
            guard,
            usb_serial=want_serial,
            configured_serial="",
            expected_model=want_model,
            transports=(),
            transport_cache=None,
            link_dead_limit_s=link_dead_limit_s,
            clock=clock,
            sleep=sleep,
            adb_host=adb_host,
            adb_port=adb_port,
            persistent_socket=persistent_socket,
        )
        self.transports = [want_serial]

    def _assert_pinned(self) -> None:
        if (
            self.serial != self.pinned_serial
            or is_wifi_serial(self.serial)
            or self.usb_serial != self.pinned_serial
            or self.expected_model != self.pinned_model
            or self.transport_cache is not None
            or self.transports != [self.pinned_serial]
        ):
            raise SessionCutoff(
                "device_guard",
                f"pinned USB invariant violated (serial={self.serial!r}, model={self.expected_model!r})",
            )

    def register_transport(self, serial: str) -> None:
        """Keep `self.transports` strictly limited to `[self.pinned_serial]`."""
        s = (serial or "").strip()
        if s == self.pinned_serial:
            if self.transports != [self.pinned_serial]:
                self.transports = [self.pinned_serial]

    def sync_wifi_if_needed(
        self,
        *,
        force: bool = False,
        min_interval_s: float = 60.0,
        allow_ui_switch: bool = True,
    ) -> dict[str, object]:
        """Hard-disable Wi-Fi sync on pinned USB build probes."""
        return {
            "ok": False,
            "action": "disabled_pinned_usb",
            "reason": "Wi-Fi sync is disabled on pinned USB build probes",
        }

    def _assert_safe_command(self, args: list[str]) -> None:
        if not args:
            return
        head = str(args[0]).strip().lower()
        if head == "uninstall":
            raise SessionCutoff(
                "device_guard",
                "pinned USB build probe forbids clearing app data or uninstalling apps",
            )
        if head == "shell":
            cmd = " ".join(str(a) for a in args[1:])
            if _DESTRUCTIVE_SHELL_RE.search(cmd):
                raise SessionCutoff(
                    "device_guard",
                    "pinned USB build probe forbids clearing app data or uninstalling apps",
                )

    def _run(self, args: list[str], timeout: int = ADB_TIMEOUT, binary_path: Path | None = None) -> str:
        self._assert_pinned()
        self._assert_safe_command(args)
        return super()._run(args, timeout=timeout, binary_path=binary_path)

    def _run_bytes(self, args: list[str], timeout: int = ADB_TIMEOUT) -> bytes:
        self._assert_pinned()
        self._assert_safe_command(args)
        return super()._run_bytes(args, timeout=timeout)

    def _shell_via_socket(self, command: str, timeout: int = ADB_TIMEOUT) -> str | None:
        self._assert_pinned()
        self._assert_safe_command(["shell", command])
        return super()._shell_via_socket(command, timeout=timeout)

    def _online_via_socket(self, timeout: float = 10.0) -> bool | None:
        self._assert_pinned()
        return super()._online_via_socket(timeout=timeout)

    def _relink(self, wait_s: float = 9.0) -> bool:
        """Retry ONLY the exact pinned USB serial and model via `adb devices -l`, or fail closed.

        Never touches `Reconnector`, `transports.json`, Wi-Fi sync, mDNS, LAN scan, or another device.
        """
        self.close()
        self._assert_pinned()
        started = float(self._clock())
        deadline = started + max(0.1, min(float(wait_s), 9.5))
        self._mark_link_lost()

        for attempt in range(self._relink_max_attempts):
            if self.link_dead_exceeded():
                break
            try:
                done = adb_mod.subprocess.run(
                    [str(self.adb), "devices", "-l"],
                    capture_output=True,
                    text=True,
                    timeout=min(4.0, max(1.0, deadline - float(self._clock()))),
                )
            except (subprocess.SubprocessError, OSError):
                done = None
            if done is not None and done.returncode == 0:
                try:
                    found = select_pinned_usb_serial(
                        done.stdout or "",
                        pinned_serial=self.pinned_serial,
                        pinned_model=self.pinned_model,
                    )
                except SessionCutoff:
                    found = ""
                if found == self.pinned_serial:
                    self.serial = self.pinned_serial
                    self.transports = [self.pinned_serial]
                    self._mark_link_ok()
                    return True
            if attempt + 1 >= self._relink_max_attempts:
                break
            remaining = deadline - float(self._clock())
            if remaining <= 0 or self.link_dead_exceeded():
                break
            self._sleep(min(self._relink_poll_s, remaining))

        self._mark_link_lost()
        return False


def open_pinned_usb_phone(
    adb: Path,
    guard,
    *,
    pinned_serial: str = PINNED_USB_SERIAL,
    pinned_model: str = PINNED_MODEL,
    clock=time.monotonic,
    sleep=time.sleep,
    link_dead_limit_s: float = LINK_DEAD_LIMIT_S,
    persistent_socket: bool = False,
    relink_poll_s: float = 0.5,
    relink_max_attempts: int = 4,
    discover_fn: Callable[..., str] | None = None,
    phone_cls: type[PinnedUsbAdbPhone] | None = None,
) -> PinnedUsbAdbPhone:
    """Discover and construct a strictly pinned USB phone for NSF2 build probes."""
    want_serial, want_model = _validate_pin_spec(pinned_serial, pinned_model)
    if discover_fn is None:
        serial = discover_pinned_usb_serial(
            adb,
            pinned_serial=want_serial,
            pinned_model=want_model,
        )
    else:
        serial = discover_fn(adb)
    clean_serial = str(serial or "").strip()
    if clean_serial != want_serial or is_wifi_serial(clean_serial):
        raise SessionCutoff(
            "device_guard",
            f"strict build probe requires pinned USB {want_serial}, got {clean_serial!r}",
        )
    cls = phone_cls or PinnedUsbAdbPhone
    phone = cls(
        adb,
        clean_serial,
        guard,
        pinned_serial=want_serial,
        pinned_model=want_model,
        clock=clock,
        sleep=sleep,
        link_dead_limit_s=link_dead_limit_s,
        persistent_socket=persistent_socket,
        relink_poll_s=relink_poll_s,
        relink_max_attempts=relink_max_attempts,
    )
    if (
        getattr(phone, "serial", "") != want_serial
        or getattr(phone, "expected_model", "") != want_model
        or getattr(phone, "transport_cache", None) is not None
    ):
        raise SessionCutoff(
            "device_guard",
            f"strict build probe phone failed pinned USB verification ({want_serial}, {want_model})",
        )
    return phone


def _check_worker_environment(worker, elements: list[Element] | None = None) -> list[Element] | None:
    driver = getattr(worker, "driver", None)
    screen = getattr(worker, "screen", None) or getattr(driver, "screen", None)
    if elements is None and screen is not None and hasattr(screen, "elements"):
        elements = screen.elements()
    if driver is not None and hasattr(driver, "check_environment"):
        driver.check_environment(elements)
    return elements


def _call_handle(fn, expected: str) -> str | None:
    try:
        sig = inspect.signature(fn)
    except (TypeError, ValueError):
        return fn()
    if "expected" in sig.parameters or any(
        p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
    ):
        return fn(expected=expected)
    return fn()


def _call_back_to_feed(poster, initial_elements: list[Element] | None = None) -> None:
    fn = getattr(poster, "_back_to_feed", None)
    if not callable(fn):
        return
    try:
        sig = inspect.signature(fn)
    except (TypeError, ValueError):
        fn()
        return
    if "initial_elements" in sig.parameters:
        fn(initial_elements=initial_elements)
    else:
        fn()


def _read_instagram_identity_only(worker) -> tuple[str | None, list[Element] | None, bool]:
    """Read Instagram @handle on Profile (or read-only own story avatar) WITHOUT calling `_back_to_feed`."""
    poster = getattr(worker, "poster", None)
    screen = getattr(worker, "screen", None) or getattr(getattr(worker, "driver", None), "screen", None)
    if poster is None:
        return None, None, False
    if not (hasattr(poster, "_tap_nav") and screen is not None and hasattr(screen, "elements")):
        return poster._handle(), None, False

    from ..post.instagram import INSTAGRAM, _HANDLE_PROFILE, _PROFILE_HANDLE

    elements: list[Element] | None = None
    try:
        if not poster._tap_nav("Profile"):
            fallback_els = screen.elements()
            _check_worker_environment(worker, fallback_els)
            own_story = getattr(poster, "_own_story_handle", None)
            return (own_story(fallback_els) if callable(own_story) else None), None, True
        elements = wait_for(screen, _HANDLE_PROFILE, 20)
    except ScreenTimeout:
        fallback_els = screen.elements()
        _check_worker_environment(worker, fallback_els)
        own_story = getattr(poster, "_own_story_handle", None)
        return (own_story(fallback_els) if callable(own_story) else None), None, True

    _check_worker_environment(worker, elements)
    height = screen.size()[1]
    titles = {
        title
        for e in elements
        if e.resource_id == f"{INSTAGRAM}:id/action_bar_title"
        and e.bounds[1] < height * 0.25
        and _PROFILE_HANDLE.fullmatch(title := (e.text or e.desc).strip())
    }
    handles = titles or {
        text
        for e in elements
        if e.bounds[1] < height * 0.25
        and (text := e.text.strip()).startswith("@")
        and _PROFILE_HANDLE.fullmatch(text)
    }
    handle = next(iter(handles)) if len(handles) == 1 else None
    return handle, elements, True


def _read_youtube_identity_only(worker) -> tuple[str | None, list[Element] | None, bool]:
    """Open ONLY YouTube's `You` tab (and optional `View channel`) WITHOUT tapping `Home` or `_back_to_feed`."""
    poster = getattr(worker, "poster", None)
    driver = getattr(worker, "driver", None)
    screen = getattr(worker, "screen", None) or getattr(driver, "screen", None)
    if not (
        poster is not None
        and hasattr(poster, "_open_you")
        and hasattr(poster, "_channel_in")
        and screen is not None
        and hasattr(screen, "elements")
    ):
        _, handle = worker._read_you_channel_and_handle()
        return handle, None, False

    from .youtube import _check_youtube_signin_block, extract_youtube_handle

    poster._open_you()
    height = screen.size()[1]
    elements: list[Element] = []
    channel: str | None = None
    yt_handle: str | None = None
    view_channel: Element | None = None
    header_bottom = height * 0.30

    for attempt in range(6):
        elements = screen.elements()
        _check_youtube_signin_block(elements)
        _check_worker_environment(worker, elements)
        channel = poster._channel_in(elements, height)
        view_channel = next(
            (
                e
                for e in filter_app_elements(elements)
                if e.enabled and e.clickable and e.says("View channel") and e.bounds[1] < height * 0.60
            ),
            None,
        )
        header_bottom = view_channel.bounds[3] if view_channel is not None else height * 0.30
        yt_handle = extract_youtube_handle([e for e in elements if e.bounds[1] < header_bottom], height)
        if channel is not None or yt_handle is not None or view_channel is not None:
            break
        clear_dialog = getattr(poster, "_clear_dialog", None)
        if callable(clear_dialog) and clear_dialog(elements):
            continue
        if driver is not None and hasattr(driver, "sleep"):
            driver.sleep(5.0)
        if attempt in (1, 3):
            try:
                poster._open_you()
            except RuntimeError:
                pass

    if yt_handle is None and (channel is not None or view_channel is not None):
        if view_channel is not None and driver is not None and driver.safe_tap(view_channel):
            driver.sleep(1.5)
            current = filter_app_elements(screen.elements())
            _check_worker_environment(worker, current)
            if not any(e.says("View channel") for e in current):
                try:
                    if hasattr(worker, "_with_optional_ocr"):
                        yt_handle, _, _ = worker._with_optional_ocr(
                            lambda els: extract_youtube_handle(els, height)
                            if any(e.says("Edit channel") for e in current)
                            else None,
                        )
                    elif any(e.says("Edit channel") for e in current):
                        yt_handle = extract_youtube_handle(current, height)
                finally:
                    screen.press_back()
                    driver.sleep(1.0)
                elements = screen.elements()
                _check_worker_environment(worker, elements)
        if yt_handle is None and hasattr(worker, "_with_optional_ocr"):
            yt_handle, _, _ = worker._with_optional_ocr(
                lambda els: extract_youtube_handle([e for e in els if e.bounds[1] < header_bottom], height),
            )

    if channel is None and yt_handle is None:
        raise NonRecoverableStop(
            "YouTube shows no account name (not signed in?)",
            scope="brand",
            kind="logged_out",
        )
    return yt_handle, elements, True


def verify_probe_account(
    worker,
    *,
    expected_handle: str = "",
    expected_user: int = PINNED_USER,
    return_to_feed: bool = True,
) -> str:
    """Verify exact User 11 account handle via identity UI BEFORE any voluntary feed activity.

    - Enforces `spec.user == expected_user` and active Android user `expected_user` (when readable).
    - Propagates `NeedsHuman` / `NonRecoverableStop` immediately with zero extra navigation.
    - Compares exact normalized handle BEFORE TikTok `_return_to_foryou()`, Instagram `_back_to_feed()`,
      or YouTube `Home` / `_back_to_feed()`.
    - On wrong or missing handle, raises `SessionCutoff("account_guard", ...)` with zero feed,
      search, or write action.
    """
    spec = getattr(worker, "spec", None)
    platform = str(getattr(spec, "platform", "") or "").strip().lower()
    if platform not in PINNED_HANDLES:
        raise SessionCutoff("account_guard", f"unsupported probe platform: {platform!r}")

    spec_user = getattr(spec, "user", None)
    if spec_user != expected_user:
        raise SessionCutoff(
            "account_guard",
            f"probe account verification requires User {expected_user}, got {spec_user!r}",
        )

    want = norm_handle_strict(expected_handle or getattr(spec, "account_handle", "") or "")
    if not want:
        raise SessionCutoff("account_guard", "expected probe account handle is empty")

    phone = getattr(worker, "phone", None) or getattr(getattr(worker, "driver", None), "phone", None)
    if phone is not None and hasattr(phone, "shell"):
        active_raw = str(phone.shell("am get-current-user") or "").strip()
        if active_raw.isdigit() and int(active_raw) != expected_user:
            raise SessionCutoff(
                "user_guard",
                f"expected Android User {expected_user}, active user is {active_raw}",
            )

    _check_worker_environment(worker)

    if platform == "instagram":
        handle, profile_els, used_identity_only = _read_instagram_identity_only(worker)
        if norm_handle_strict(handle or "") != want:
            raise SessionCutoff("account_guard", "could not verify the exact vtubers account")
        if return_to_feed and used_identity_only and profile_els is not None:
            _call_back_to_feed(worker.poster, initial_elements=profile_els)
        return str(handle)

    if platform == "youtube":
        handle, you_els, used_identity_only = _read_youtube_identity_only(worker)
        if norm_handle_strict(handle or "") != want:
            raise SessionCutoff("account_guard", "could not verify the exact vtubers account")
        if return_to_feed and used_identity_only:
            driver = getattr(worker, "driver", None)
            screen = getattr(worker, "screen", None) or getattr(driver, "screen", None)
            height = screen.size()[1] if screen is not None else 2400
            home_tabs = [
                e
                for e in filter_app_elements(you_els or [])
                if (e.desc or e.text or "").strip() == "Home" and e.bounds[1] > height * 0.85
            ]
            if home_tabs and driver is not None and hasattr(driver, "safe_tap"):
                driver.safe_tap(min(home_tabs, key=lambda e: e.bounds[1]))
                if hasattr(driver, "sleep"):
                    driver.sleep(2.0)
            else:
                _call_back_to_feed(worker.poster)
        return str(handle)

    # TikTok: read Profile identity first; NEVER call `_return_to_foryou()` before exact match.
    handle = _call_handle(worker.poster._handle, want)
    if norm_handle_strict(handle or "") != want:
        raise SessionCutoff("account_guard", "could not verify the exact vtubers account")
    if return_to_feed and hasattr(worker, "_return_to_foryou"):
        worker._return_to_foryou()
    return str(handle)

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
from ..ui import Element, ScreenTimeout, Signature, clear_blockers, find_exact, is_system_nav, wait_for
from .base import SessionCutoff, filter_app_elements
from .seed_steer import norm_handle_strict, strip_bidi

log = logging.getLogger("robotapp")

PINNED_USB_SERIAL = "0953925324001286"
PINNED_MODEL = "Infinix_X6815D"
PINNED_USER = 11
_MDNS_USB_RE = re.compile(r"^adb-([A-Za-z0-9]+)-")
_MDNS_TLS_FULL_RE = re.compile(r"^adb-([A-Za-z0-9]+)-([A-Za-z0-9]+)\._adb-tls-connect\._tcp$")
_FORBIDDEN_TRANSPORT_SUBCMDS = frozenset({"connect", "disconnect", "pair", "mdns", "tcpip", "uninstall"})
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


def is_verified_mdns_serial(serial: str, *, pinned_serial: str = PINNED_USB_SERIAL) -> bool:
    """True only for exact `adb-<pinned_serial>-<alnum_nonce>._adb-tls-connect._tcp`."""
    want_serial = (pinned_serial or "").strip()
    clean = (serial or "").strip()
    if not want_serial or not clean or _has_forbidden_identity_token(clean):
        return False
    match = _MDNS_TLS_FULL_RE.fullmatch(clean)
    return bool(match and match.group(1) == want_serial)


def _models_match_exact(actual: str, expected: str) -> bool:
    """Exact model comparison allowing Android's space vs `adb devices -l` underscore."""
    raw_actual = (actual or "").strip()
    raw_expected = (expected or "").strip()
    if (
        not raw_actual
        or not raw_expected
        or "\n" in raw_actual
        or "\r" in raw_actual
        or _has_forbidden_identity_token(raw_actual)
        or _is_forbidden_model(raw_actual)
    ):
        return False
    return raw_actual.replace(" ", "_") == raw_expected.replace(" ", "_")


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


def select_pinned_transport_serial(
    inventory: str,
    *,
    pinned_serial: str = PINNED_USB_SERIAL,
    pinned_model: str = PINNED_MODEL,
    allow_verified_mdns: bool = False,
    prefer_transport: str = "",
) -> tuple[str, str]:
    """Select an unambiguous pinned transport from `adb devices -l` before any device contact.

    - Default (`allow_verified_mdns=False`): strictly USB-only via `select_pinned_usb_serial`.
    - Opt-in (`allow_verified_mdns=True`): prefers exact USB if available; otherwise accepts
      ONLY a single existing paired active `adb-<pinned_serial>-<nonce>._adb-tls-connect._tcp`
      row with `state == 'device'` and exact `model:<pinned_model>`. Rejects IP transports,
      pairing/non-TLS/malformed/similar aliases, conflicting rows, and forbidden tokens.
    """
    if not isinstance(allow_verified_mdns, bool):
        raise ValueError("allow_verified_mdns must be a strict boolean")
    if not allow_verified_mdns:
        return (
            select_pinned_usb_serial(
                inventory,
                pinned_serial=pinned_serial,
                pinned_model=pinned_model,
            ),
            "usb",
        )

    want_serial, want_model = _validate_pin_spec(pinned_serial, pinned_model)
    rows = parse_devices_long_rows(inventory)
    if not rows:
        raise SessionCutoff(
            "device_guard",
            f"no connected ADB device; build probe requires USB {want_serial} or verified mDNS ({want_model})",
        )

    usb_rows = [row for row in rows if row.serial == want_serial]
    alias_rows = [row for row in rows if row.serial != want_serial and want_serial in row.serial]

    for row in alias_rows:
        if (
            row.has_forbidden_token
            or row.has_conflicting_model
            or (row.model and row.model != want_model)
        ):
            raise SessionCutoff(
                "device_guard",
                f"contradictory ADB identity for pinned device {want_serial}: {row.serial!r} ({row.model or 'unknown'})",
            )

    if usb_rows:
        if len(usb_rows) != 1:
            raise SessionCutoff(
                "device_guard",
                f"conflicting ADB rows ({len(usb_rows)}) for pinned USB {want_serial}",
            )
        row = usb_rows[0]
        if is_wifi_serial(row.serial):
            raise SessionCutoff(
                "device_guard",
                f"wireless ADB transport {row.serial!r} rejected for pinned USB {want_serial}",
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
        # Keep preferring exact USB on fresh discovery; only stay on an already-pinned verified mDNS
        # transport when re-verifying it after USB plugged in mid-run (prevents yt_fx_12 cleanup loss).
        if not (prefer_transport and prefer_transport != want_serial and any(a.serial == prefer_transport for a in alias_rows)):
            return want_serial, "usb"

    if alias_rows:
        for row in alias_rows:
            if not is_verified_mdns_serial(row.serial, pinned_serial=want_serial):
                raise SessionCutoff(
                    "device_guard",
                    f"malformed or non-TLS mDNS alias {row.serial!r} rejected for pinned device {want_serial}",
                )
        if len(alias_rows) != 1:
            raise SessionCutoff(
                "device_guard",
                f"conflicting verified mDNS ADB rows ({len(alias_rows)}) for pinned device {want_serial}",
            )
        row = alias_rows[0]
        if row.has_forbidden_token or _is_forbidden_model(row.model):
            raise SessionCutoff(
                "device_guard",
                f"forbidden foreign device {row.serial!r} ({row.model or 'unknown'}) rejected",
            )
        if row.state != "device":
            raise SessionCutoff(
                "device_guard",
                f"paired mDNS transport {row.serial!r} is in state {row.state!r}, expected 'device'",
            )
        if row.has_conflicting_model or row.model != want_model:
            raise SessionCutoff(
                "device_guard",
                f"paired mDNS transport {row.serial!r} model {row.model!r} does not match {want_model!r}",
            )
        return row.serial, "verified_mdns"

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
                f"wireless ADB transport {row.serial!r} rejected; requires USB {want_serial} or exact paired mDNS TLS alias",
            )
    raise SessionCutoff(
        "device_guard",
        f"foreign USB device {rows[0].serial!r} rejected; build probe requires {want_serial}",
    )


def discover_pinned_usb_serial(
    adb: Path,
    *,
    pinned_serial: str = PINNED_USB_SERIAL,
    pinned_model: str = PINNED_MODEL,
    timeout: float = 10.0,
) -> str:
    """Query `adb devices -l` only (never cache, connect, mDNS, or LAN scan) and validate pin."""
    serial, _ = discover_pinned_transport_serial(
        adb,
        pinned_serial=pinned_serial,
        pinned_model=pinned_model,
        allow_verified_mdns=False,
        timeout=timeout,
    )
    return serial


def discover_pinned_transport_serial(
    adb: Path,
    *,
    pinned_serial: str = PINNED_USB_SERIAL,
    pinned_model: str = PINNED_MODEL,
    allow_verified_mdns: bool = False,
    timeout: float = 10.0,
) -> tuple[str, str]:
    """Query `adb devices -l` only (never cache, connect, mdns, pair, or LAN scan) and validate pin."""
    if not isinstance(allow_verified_mdns, bool):
        raise ValueError("allow_verified_mdns must be a strict boolean")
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
    return select_pinned_transport_serial(
        done.stdout or "",
        pinned_serial=want_serial,
        pinned_model=want_model,
        allow_verified_mdns=allow_verified_mdns,
    )


class _PinnedTransportAdbPhone(AdbPhone):
    """Base opt-in `AdbPhone` strictly pinned to one verified transport and hardware identity."""

    transport_kind: str = "usb"
    _wifi_sync_action: str = "disabled_pinned_transport"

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
        relink_max_attempts: int = 10,
        verify_identity_on_relink: bool = False,
    ) -> None:
        want_serial, want_model = _validate_pin_spec(pinned_serial, pinned_model)
        clean_serial = (serial or "").strip()
        self._validate_transport_serial(clean_serial, want_serial)
        if usb_serial and usb_serial.strip() != want_serial:
            raise SessionCutoff(
                "device_guard",
                f"pinned phone rejected mismatched usb_serial {usb_serial!r}",
            )
        if configured_serial and configured_serial.strip() != clean_serial:
            raise SessionCutoff(
                "device_guard",
                f"pinned phone rejected configured_serial {configured_serial!r}",
            )
        if expected_model and expected_model.strip() != want_model:
            raise SessionCutoff(
                "device_guard",
                f"pinned phone requires model {want_model!r}, got {expected_model!r}",
            )
        if transport_cache is not None:
            raise SessionCutoff(
                "device_guard",
                "pinned phone forbids transport_cache / cached serial inference",
            )
        for cand in transports:
            c = (cand or "").strip()
            if c and c != clean_serial:
                raise SessionCutoff(
                    "device_guard",
                    f"pinned phone rejected extra transport {c!r}",
                )

        self.pinned_serial = want_serial
        self.pinned_model = want_model
        self.pinned_transport = clean_serial
        self._relink_poll_s = max(0.05, float(relink_poll_s))
        self._relink_max_attempts = max(1, int(relink_max_attempts))
        self._verify_identity_on_relink = bool(verify_identity_on_relink)

        super().__init__(
            adb,
            clean_serial,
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
        self.transports = [clean_serial]

    def _validate_transport_serial(self, clean_serial: str, want_serial: str) -> None:
        raise NotImplementedError

    def _is_transport_valid(self, serial: str) -> bool:
        raise NotImplementedError

    def _assert_pinned(self) -> None:
        if (
            self.serial != self.pinned_transport
            or not self._is_transport_valid(self.serial)
            or self.usb_serial != self.pinned_serial
            or self.expected_model != self.pinned_model
            or self.transport_cache is not None
            or self.transports != [self.pinned_transport]
        ):
            raise SessionCutoff(
                "device_guard",
                f"pinned transport invariant violated (serial={self.serial!r}, model={self.expected_model!r})",
            )

    def register_transport(self, serial: str) -> None:
        """Keep `self.transports` strictly limited to `[self.pinned_transport]`."""
        s = (serial or "").strip()
        if s == self.pinned_transport:
            if self.transports != [self.pinned_transport]:
                self.transports = [self.pinned_transport]

    def sync_wifi_if_needed(
        self,
        *,
        force: bool = False,
        min_interval_s: float = 60.0,
        allow_ui_switch: bool = True,
    ) -> dict[str, object]:
        """Hard-disable Wi-Fi sync on pinned build probes."""
        return {
            "ok": False,
            "action": self._wifi_sync_action,
            "reason": "Wi-Fi sync is disabled on pinned build probes",
        }

    def _assert_safe_command(self, args: list[str]) -> None:
        if not args:
            return
        head = str(args[0]).strip().lower()
        if head in _FORBIDDEN_TRANSPORT_SUBCMDS:
            raise SessionCutoff(
                "device_guard",
                f"pinned build probe forbids adb {head!r} command",
            )
        if head == "shell":
            cmd = " ".join(str(a) for a in args[1:])
            if _DESTRUCTIVE_SHELL_RE.search(cmd):
                raise SessionCutoff(
                    "device_guard",
                    "pinned build probe forbids clearing app data or uninstalling apps",
                )

    def _read_prop_direct(self, prop_name: str, *, timeout: float = 10.0) -> str:
        """Run one uncached read-only `getprop` directly on the pinned transport without relinking."""
        self._assert_pinned()
        if self.guard is not None:
            self.guard.check("verify pinned device identity")
        try:
            done = adb_mod.subprocess.run(
                [str(self.adb), "-s", self.serial, "shell", f"getprop {prop_name}"],
                capture_output=True,
                text=True,
                timeout=timeout,
            )
        except (subprocess.SubprocessError, OSError) as exc:
            raise SessionCutoff(
                "device_guard",
                f"pinned transport {self.serial!r} getprop {prop_name} failed: {type(exc).__name__}",
            ) from exc
        if done.returncode != 0:
            raise SessionCutoff(
                "device_guard",
                f"pinned transport {self.serial!r} getprop {prop_name} exited {done.returncode}",
            )
        raw = done.stdout
        if isinstance(raw, bytes):
            raw = raw.decode("utf-8", "replace")
        return str(raw or "").strip()

    def verify_hardware_identity(self, *, timeout: float = 10.0) -> tuple[str, str]:
        """Independently verify `ro.serialno` and `ro.product.model` on the pinned transport."""
        actual_serial = self._read_prop_direct("ro.serialno", timeout=timeout)
        if (
            not actual_serial
            or "\n" in actual_serial
            or "\r" in actual_serial
            or _has_forbidden_identity_token(actual_serial)
            or actual_serial != self.pinned_serial
        ):
            raise SessionCutoff(
                "device_guard",
                f"pinned transport {self.serial!r} ro.serialno {actual_serial!r} does not match {self.pinned_serial!r}",
            )
        actual_model = self._read_prop_direct("ro.product.model", timeout=timeout)
        if not _models_match_exact(actual_model, self.pinned_model):
            raise SessionCutoff(
                "device_guard",
                f"pinned transport {self.serial!r} ro.product.model {actual_model!r} does not match {self.pinned_model!r}",
            )
        return actual_serial, actual_model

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
        """Retry ONLY the exact pinned transport via `adb devices -l`, or fail closed.

        Never touches `Reconnector`, `transports.json`, Wi-Fi sync, `adb connect`, `adb mdns`,
        `adb pair`, LAN scan, or another device/transport.
        """
        self.close()
        self._assert_pinned()
        started = float(self._clock())
        deadline = started + max(0.1, min(float(wait_s), 9.5))
        self._mark_link_lost()
        allow_mdns = self.transport_kind == "verified_mdns"

        for attempt in range(self._relink_max_attempts):
            if self.link_dead_exceeded():
                break
            if self.guard is not None:
                self.guard.check("relink pinned transport")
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
                    found_serial, found_kind = select_pinned_transport_serial(
                        done.stdout or "",
                        pinned_serial=self.pinned_serial,
                        pinned_model=self.pinned_model,
                        allow_verified_mdns=allow_mdns,
                        prefer_transport=self.pinned_transport if allow_mdns else "",
                    )
                except SessionCutoff:
                    found_serial, found_kind = "", ""
                if found_serial == self.pinned_transport and found_kind == self.transport_kind:
                    identity_ok = True
                    if self._verify_identity_on_relink:
                        try:
                            self.verify_hardware_identity(
                                timeout=min(4.0, max(1.0, deadline - float(self._clock()))),
                            )
                        except SessionCutoff:
                            identity_ok = False
                    if identity_ok:
                        self.serial = self.pinned_transport
                        self.transports = [self.pinned_transport]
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


class PinnedUsbAdbPhone(_PinnedTransportAdbPhone):
    """Opt-in `AdbPhone` subclass strictly pinned to one USB serial and exact model."""

    transport_kind: str = "usb"
    _wifi_sync_action: str = "disabled_pinned_usb"

    def _validate_transport_serial(self, clean_serial: str, want_serial: str) -> None:
        if clean_serial != want_serial or is_wifi_serial(clean_serial):
            raise SessionCutoff(
                "device_guard",
                f"pinned USB phone requires serial {want_serial!r}, got {clean_serial!r}",
            )

    def _is_transport_valid(self, serial: str) -> bool:
        return serial == self.pinned_serial and not is_wifi_serial(serial)


class PinnedVerifiedMdnsAdbPhone(_PinnedTransportAdbPhone):
    """Opt-in `AdbPhone` strictly pinned to one paired active mDNS TLS row and hardware identity."""

    transport_kind: str = "verified_mdns"
    _wifi_sync_action: str = "disabled_pinned_mdns"

    def __init__(self, *args, **kwargs) -> None:
        kwargs["verify_identity_on_relink"] = True
        super().__init__(*args, **kwargs)

    def _validate_transport_serial(self, clean_serial: str, want_serial: str) -> None:
        if not is_verified_mdns_serial(clean_serial, pinned_serial=want_serial):
            raise SessionCutoff(
                "device_guard",
                f"pinned verified mDNS phone requires exact TLS alias for {want_serial!r}, got {clean_serial!r}",
            )

    def _is_transport_valid(self, serial: str) -> bool:
        return is_verified_mdns_serial(serial, pinned_serial=self.pinned_serial)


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
    relink_max_attempts: int = 10,
    handshake_timeout_s: float = 10.0,
    discover_fn: Callable[..., str] | None = None,
    phone_cls: type[PinnedUsbAdbPhone] | None = None,
) -> PinnedUsbAdbPhone:
    """Discover and construct a strictly pinned USB phone for NSF2 build probes."""
    if guard is not None:
        guard.check("discover pinned USB phone")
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
    ctor_kwargs: dict[str, object] = {
        "pinned_serial": want_serial,
        "pinned_model": want_model,
        "clock": clock,
        "sleep": sleep,
        "link_dead_limit_s": link_dead_limit_s,
        "persistent_socket": persistent_socket,
        "relink_poll_s": relink_poll_s,
        "relink_max_attempts": relink_max_attempts,
    }
    try:
        cls_sig = inspect.signature(cls)
        if "verify_identity_on_relink" in cls_sig.parameters or any(
            p.kind == inspect.Parameter.VAR_KEYWORD for p in cls_sig.parameters.values()
        ):
            ctor_kwargs["verify_identity_on_relink"] = True
    except (TypeError, ValueError):
        ctor_kwargs["verify_identity_on_relink"] = True
    phone = cls(adb, clean_serial, guard, **ctor_kwargs)
    verify_fn = getattr(phone, "verify_hardware_identity", None)
    if callable(verify_fn):
        verify_fn(timeout=handshake_timeout_s)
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


def open_pinned_probe_phone(
    adb: Path,
    guard,
    *,
    pinned_serial: str = PINNED_USB_SERIAL,
    pinned_model: str = PINNED_MODEL,
    allow_verified_mdns: bool = False,
    clock=time.monotonic,
    sleep=time.sleep,
    link_dead_limit_s: float = LINK_DEAD_LIMIT_S,
    persistent_socket: bool = False,
    relink_poll_s: float = 0.5,
    relink_max_attempts: int = 10,
    handshake_timeout_s: float = 10.0,
) -> _PinnedTransportAdbPhone:
    """Discover, construct, and hardware-verify a pinned USB or paired mDNS TLS phone."""
    if not isinstance(allow_verified_mdns, bool):
        raise ValueError("allow_verified_mdns must be a strict boolean")
    want_serial, want_model = _validate_pin_spec(pinned_serial, pinned_model)
    if guard is not None:
        guard.check("discover pinned transport")
    transport_serial, kind = discover_pinned_transport_serial(
        adb,
        pinned_serial=want_serial,
        pinned_model=want_model,
        allow_verified_mdns=allow_verified_mdns,
    )
    if kind == "usb":
        phone: _PinnedTransportAdbPhone = PinnedUsbAdbPhone(
            adb,
            transport_serial,
            guard,
            pinned_serial=want_serial,
            pinned_model=want_model,
            clock=clock,
            sleep=sleep,
            link_dead_limit_s=link_dead_limit_s,
            persistent_socket=persistent_socket,
            relink_poll_s=relink_poll_s,
            relink_max_attempts=relink_max_attempts,
            verify_identity_on_relink=True,
        )
    elif kind == "verified_mdns" and allow_verified_mdns:
        phone = PinnedVerifiedMdnsAdbPhone(
            adb,
            transport_serial,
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
    else:
        raise SessionCutoff(
            "device_guard",
            f"unsupported pinned transport kind {kind!r} for {transport_serial!r}",
        )
    phone.verify_hardware_identity(timeout=handshake_timeout_s)
    if (
        getattr(phone, "serial", "") != transport_serial
        or getattr(phone, "pinned_serial", "") != want_serial
        or getattr(phone, "expected_model", "") != want_model
        or getattr(phone, "transport_cache", None) is not None
    ):
        raise SessionCutoff(
            "device_guard",
            f"strict build probe phone failed pinned transport verification ({transport_serial!r}, {want_model})",
        )
    return phone


def verify_u2_binding(raw_screen, phone, *, expected_serial: str) -> tuple[int, int]:
    """Verify U2 attached to the exact pinned transport and answers a basic screen handshake."""
    def _detach_safe() -> None:
        detach = getattr(raw_screen, "detach", None)
        if callable(detach):
            try:
                detach()
            except Exception:  # noqa: BLE001
                pass

    live_serial = str(getattr(phone, "serial", "") or "").strip()
    if live_serial != expected_serial:
        _detach_safe()
        raise SessionCutoff(
            "device_guard",
            f"pinned transport drifted during U2 connect ({live_serial!r} != {expected_serial!r})",
        )
    screen_serial = str(getattr(raw_screen, "serial", "") or "").strip()
    if screen_serial and screen_serial != expected_serial:
        _detach_safe()
        raise SessionCutoff(
            "device_guard",
            f"U2 bound to unexpected serial {screen_serial!r}, expected {expected_serial!r}",
        )
    try:
        dims = raw_screen.size()
    except Exception as exc:  # noqa: BLE001
        _detach_safe()
        raise SessionCutoff(
            "device_guard",
            f"U2 screen handshake failed on {expected_serial!r}: {type(exc).__name__}",
        ) from exc
    if (
        not isinstance(dims, (tuple, list))
        or len(dims) != 2
        or not all(isinstance(v, int) and v > 0 for v in dims)
    ):
        _detach_safe()
        raise SessionCutoff(
            "device_guard",
            f"U2 screen returned invalid dimensions {dims!r} on {expected_serial!r}",
        )
    return int(dims[0]), int(dims[1])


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
    extra_kw = {"strict_ocr": True} if "strict_ocr" in sig.parameters else {}
    if "expected" in sig.parameters or any(
        p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
    ):
        return fn(expected=expected, **extra_kw)
    pos = [
        p
        for p in sig.parameters.values()
        if p.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
    ]
    if any(p.default is inspect.Parameter.empty for p in pos) or any(
        p.kind == inspect.Parameter.VAR_POSITIONAL for p in sig.parameters.values()
    ):
        return fn(expected, **extra_kw)
    return fn(**extra_kw)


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


_ANDROID_RES_ID_HANDLE_RE = re.compile(r"^@\d{5,}$")
_STRICT_HANDLE_TOKEN_RE = re.compile(r"^@([A-Za-z0-9._]{2,32})$")
_OCR_AT_HANDLE_RE = re.compile(r"@\s?([A-Za-z0-9._|-]{3,35})")
_TT_PROBE_PROFILE_SIG = Signature(
    "tiktok probe profile",
    any_of=("Edit profile", "Followers", "Follower", "Profile menu", "Profile views", "Profile photo", "Share profile"),
    none_of=("For You",),
)


def _match_ocr_handle_in_header(
    elements: list[Element],
    *,
    height: int,
    max_y_frac: float,
    expected_handle: str,
    allow_bare: bool = False,
) -> str | None:
    """Confirm `expected_handle` from header `vision:ocr` elements by exact match only (never folds lookalikes)."""
    want = norm_handle_strict(expected_handle)
    if not want:
        return None
    y_limit = height * max_y_frac
    title_bar_y_limit = height * 0.14
    for el in filter_app_elements(elements):
        if el.resource_id != "vision:ocr":
            continue
        if el.bounds[1] >= y_limit:
            continue
        for raw in (el.text, el.desc):
            txt = strip_bidi(raw or "").strip()
            if not txt:
                continue
            for match in _OCR_AT_HANDLE_RE.finditer(txt):
                cand = match.group(1).strip("._|-")
                if not cand or _ANDROID_RES_ID_HANDLE_RE.fullmatch(f"@{cand}"):
                    continue
                if norm_handle_strict(cand) == want:
                    return f"@{cand}"
            if allow_bare and el.bounds[1] < title_bar_y_limit and (el.bounds[3] == 0 or el.bounds[3] <= height * 0.16):
                # Bare tokens are allowed ONLY inside the actual title bar strip, and must match exact full token!
                if norm_handle_strict(txt) == want:
                    return txt
    return None


def _read_screen_ocr(worker, screen) -> list[Element]:
    from ..adb import _is_fatal_adb_guard
    from ..errors import AbortPost, RobotError
    from .base import _is_fatal_stop

    if hasattr(worker, "_with_optional_ocr"):
        try:
            _, ocr_els, _ = worker._with_optional_ocr(lambda _els: None)
            if ocr_els:
                return list(ocr_els)
        except Exception as exc:  # noqa: BLE001
            if _is_fatal_stop(exc) or _is_fatal_adb_guard(exc) or isinstance(exc, (AbortPost, RobotError)):
                raise
    try:
        sig = inspect.signature(screen.elements)
        if "force_ocr" in sig.parameters:
            return list(screen.elements(force_ocr=True))
    except Exception as exc:  # noqa: BLE001
        if _is_fatal_stop(exc) or _is_fatal_adb_guard(exc) or isinstance(exc, (AbortPost, RobotError)):
            raise
    return []


def _extract_instagram_profile_handle(elements: list[Element], height: int, *, instagram_pkg: str, handle_re) -> str | None:
    titles: set[str] = set()
    for e in elements:
        if e.resource_id == f"{instagram_pkg}:id/action_bar_title" and e.bounds[1] < height * 0.25:
            title = strip_bidi(e.text or e.desc).strip()
            if title and handle_re.fullmatch(title):
                titles.add(title)
    if titles:
        return next(iter(titles)) if len(titles) == 1 else None
    at_handles: set[str] = set()
    for e in elements:
        if e.bounds[1] >= height * 0.25:
            continue
        if is_system_nav(e) or (e.resource_id or "").startswith("com.android.systemui:"):
            continue
        txt = strip_bidi(e.text or "").strip()
        if txt.startswith("@") and not _ANDROID_RES_ID_HANDLE_RE.fullmatch(txt) and handle_re.fullmatch(txt):
            at_handles.add(txt)
    return next(iter(at_handles)) if len(at_handles) == 1 else None


def _read_instagram_identity_only(worker, *, expected_handle: str = "") -> tuple[str | None, list[Element] | None, bool]:
    """Read Instagram @handle on Profile (or read-only own story avatar) WITHOUT calling `_back_to_feed`."""
    poster = getattr(worker, "poster", None)
    driver = getattr(worker, "driver", None)
    screen = getattr(worker, "screen", None) or getattr(driver, "screen", None)
    if poster is None:
        return None, None, False
    if not (hasattr(poster, "_tap_nav") and screen is not None and hasattr(screen, "elements")):
        return poster._handle(), None, False

    from ..post.instagram import INSTAGRAM, _HANDLE_PROFILE, _PROFILE_HANDLE

    sleep_fn = getattr(driver, "sleep", None) if callable(getattr(driver, "sleep", None)) else time.sleep
    own_story = getattr(poster, "_own_story_handle", None)
    elements: list[Element] | None = None
    for attempt in range(2):
        try:
            tapped = poster._tap_nav("Profile")
            if not tapped:
                fallback_els = screen.elements()
                _check_worker_environment(worker, fallback_els)
                story_handle = own_story(fallback_els) if callable(own_story) else None
                if story_handle is not None:
                    return story_handle, None, True
                if attempt == 0 and callable(getattr(screen, "tap", None)):
                    try:
                        clear_blockers(screen, fallback_els, ("Profile", "Home"), platform="instagram", allow_unknown_dismiss=False)
                    except Exception as exc:  # noqa: BLE001
                        from ..ui import _is_fatal_guard_error

                        if _is_fatal_guard_error(exc):
                            raise
                    sleep_fn(0.4)
                    continue
                return None, None, True
            elements = wait_for(screen, _HANDLE_PROFILE, 12 if attempt == 0 else 10)
            break
        except ScreenTimeout:
            fallback_els = screen.elements()
            _check_worker_environment(worker, fallback_els)
            story_handle = own_story(fallback_els) if callable(own_story) else None
            if story_handle is not None:
                return story_handle, None, True
            if attempt == 0 and callable(getattr(screen, "tap", None)):
                try:
                    clear_blockers(screen, fallback_els, ("Profile", "Edit profile"), platform="instagram", allow_unknown_dismiss=False)
                except Exception as exc:  # noqa: BLE001
                    from ..ui import _is_fatal_guard_error

                    if _is_fatal_guard_error(exc):
                        raise
                sleep_fn(0.4)
                continue
            return None, None, True

    if elements is None:
        return None, None, True

    _check_worker_environment(worker, elements)
    height = screen.size()[1]
    handle = _extract_instagram_profile_handle(elements, height, instagram_pkg=INSTAGRAM, handle_re=_PROFILE_HANDLE)
    if handle is None:
        # Profile container matched before action_bar_title hydrated; allow one short settle re-read.
        sleep_fn(0.6)
        settled = screen.elements()
        _check_worker_environment(worker, settled)
        elements = settled
        handle = _extract_instagram_profile_handle(settled, height, instagram_pkg=INSTAGRAM, handle_re=_PROFILE_HANDLE)
    if handle is None and expected_handle:
        ocr_els = _read_screen_ocr(worker, screen)
        if ocr_els:
            handle = _match_ocr_handle_in_header(
                ocr_els, height=height, max_y_frac=0.14, expected_handle=expected_handle, allow_bare=True,
            ) or _match_ocr_handle_in_header(
                ocr_els, height=height, max_y_frac=0.25, expected_handle=expected_handle, allow_bare=False,
            )
    return handle, elements, True


def _is_tiktok_profile_tree(elements: list[Element]) -> bool:
    if any(e.resource_id.endswith((":id/video_seek_bar", ":id/long_press_layout")) for e in elements):
        return False
    if find_exact(elements, "For You") is not None:
        return False
    if any("continue editing" in (e.text or e.desc or "").lower() for e in elements):
        return False
    for e in elements:
        if e.resource_id.endswith((":id/ta5", ":id/t_3")):
            raw = strip_bidi(e.text or "").strip()
            if raw.startswith("@") and " " not in raw and not _ANDROID_RES_ID_HANDLE_RE.fullmatch(raw):
                return True
    if _TT_PROBE_PROFILE_SIG.matches(elements):
        return True
    has_exact_edit = any(e.says("Edit") for e in elements)
    has_profile_ctx = any(e.says(lbl) for e in elements for lbl in ("Share profile", "Add bio", "Likes", "Profile"))
    return has_exact_edit and has_profile_ctx


def _extract_tiktok_profile_handle(elements: list[Element], height: int) -> str | None:
    for e in elements:
        if e.resource_id.endswith((":id/ta5", ":id/t_3")) and e.bounds[1] < height * 0.55:
            raw = strip_bidi(e.text or "").strip()
            if raw.startswith("@") and " " not in raw and not _ANDROID_RES_ID_HANDLE_RE.fullmatch(raw):
                return raw
    for e in filter_app_elements(elements):
        if e.bounds[1] >= height * 0.48:
            continue
        if e.resource_id.endswith((":id/desc", ":id/tb5", ":id/r6y")):
            continue
        for val in (e.text, e.desc):
            raw = strip_bidi(val or "").strip()
            if _STRICT_HANDLE_TOKEN_RE.fullmatch(raw) and not _ANDROID_RES_ID_HANDLE_RE.fullmatch(raw):
                return raw
    return None


def _read_tiktok_identity_only(worker, *, expected_handle: str = "") -> tuple[str | None, list[Element] | None, bool]:
    """Verify TikTok @handle on Profile only, immune to For You 'Following' and '@2131829834' resource IDs."""
    poster = getattr(worker, "poster", None)
    driver = getattr(worker, "driver", None)
    screen = getattr(worker, "screen", None) or getattr(driver, "screen", None)
    if poster is None or screen is None or not hasattr(screen, "elements") or not hasattr(screen, "size"):
        return _call_handle(worker.poster._handle, expected_handle), None, False
    if not hasattr(poster, "_tap_nav"):
        return _call_handle(worker.poster._handle, expected_handle), None, False

    sleep_fn = getattr(driver, "sleep", None) if callable(getattr(driver, "sleep", None)) else time.sleep
    height = screen.size()[1]

    def _tap_profile(cur_els: list[Element]) -> bool:
        matches = [
            e
            for e in cur_els
            if not is_system_nav(e)
            and not (e.resource_id or "").startswith("com.android.systemui:")
            and e.enabled
            and e.bounds[1] >= height * 0.85
            and (e.says("Profile") or e.resource_id.endswith(":id/ose"))
        ]
        if matches and callable(getattr(screen, "tap", None)):
            target = next((e for e in matches if e.clickable), matches[0])
            screen.tap(target)
            return True
        tap_nav = getattr(poster, "_tap_nav", None)
        if callable(tap_nav):
            return bool(tap_nav("Profile"))
        return False

    elements = screen.elements()
    _check_worker_environment(worker, elements)

    for attempt in range(3):
        if _is_tiktok_profile_tree(elements):
            break
        draft = find_exact(elements, "Save draft")
        if draft is not None and callable(getattr(screen, "tap", None)):
            screen.tap(draft)
            sleep_fn(0.5)
            elements = screen.elements()
            _check_worker_environment(worker, elements)
            continue
        if not _tap_profile(elements):
            if callable(getattr(screen, "tap", None)):
                try:
                    clear_blockers(screen, elements, ("Profile", "Home"), platform="tiktok", allow_unknown_dismiss=False)
                except Exception as exc:  # noqa: BLE001
                    from ..ui import _is_fatal_guard_error

                    if _is_fatal_guard_error(exc):
                        raise
            if attempt == 1 and callable(getattr(getattr(screen, "raw", screen), "press_back", None)):
                screen.press_back()
            sleep_fn(0.5)
            elements = screen.elements()
            _check_worker_environment(worker, elements)
            continue
        try:
            elements = wait_for(screen, _TT_PROBE_PROFILE_SIG, 8.0)
        except ScreenTimeout:
            elements = screen.elements()
        _check_worker_environment(worker, elements)
        if _is_tiktok_profile_tree(elements):
            break
        if attempt == 1 and callable(getattr(getattr(screen, "raw", screen), "press_back", None)):
            screen.press_back()
            sleep_fn(0.4)
            elements = screen.elements()

    if not _is_tiktok_profile_tree(elements):
        return None, elements, True

    handle = _extract_tiktok_profile_handle(elements, height)
    if handle is None:
        sleep_fn(0.6)
        elements = screen.elements()
        _check_worker_environment(worker, elements)
        if _is_tiktok_profile_tree(elements):
            handle = _extract_tiktok_profile_handle(elements, height)
    if handle is None and expected_handle:
        ocr_els = _read_screen_ocr(worker, screen)
        if ocr_els:
            handle = _match_ocr_handle_in_header(
                ocr_els, height=height, max_y_frac=0.50, expected_handle=expected_handle, allow_bare=False,
            )
    return handle, elements, True


def _extract_youtube_handle_robust(
    elements: list[Element],
    height: int,
    *,
    expected_handle: str = "",
) -> str | None:
    from .youtube import extract_youtube_handle

    # Prefer unambiguous accessibility @handle first; never fold lookalike characters on a11y OR OCR.
    a11y_els = [e for e in elements if e.resource_id != "vision:ocr"]
    exact_a11y = extract_youtube_handle(a11y_els, height)
    if exact_a11y is not None:
        return exact_a11y
    direct = extract_youtube_handle(elements, height)
    if direct is not None:
        return direct
    # RapidOCR sometimes inserts whitespace between "@" and the ASCII handle (e.g. "@ vtubersclips90").
    # Normalize ONLY that whitespace on vision:ocr elements — never fold lookalike characters.
    ocr_norm: list[Element] = []
    for e in elements:
        if e.resource_id != "vision:ocr":
            continue
        raw_t = strip_bidi(e.text or "")
        raw_d = strip_bidi(e.desc or "")
        norm_t = re.sub(r"@\s+([A-Za-z0-9._-]{3,35})", r"@\1", raw_t)
        norm_d = re.sub(r"@\s+([A-Za-z0-9._-]{3,35})", r"@\1", raw_d)
        if norm_t != raw_t or norm_d != raw_d:
            ocr_norm.append(
                Element(
                    text=norm_t,
                    desc=norm_d,
                    resource_id=e.resource_id,
                    bounds=e.bounds,
                    clickable=e.clickable,
                    enabled=e.enabled,
                    selected=e.selected,
                    checked=e.checked,
                )
            )
    if ocr_norm:
        return extract_youtube_handle(ocr_norm, height)
    return None


def _read_youtube_identity_only(
    worker,
    *,
    expected_handle: str = "",
) -> tuple[str | None, list[Element] | None, bool]:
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

    from .youtube import _check_youtube_signin_block

    poster._open_you()
    height = screen.size()[1]
    elements: list[Element] = []
    channel: str | None = None
    yt_handle: str | None = None
    view_channel: Element | None = None
    header_bottom = height * 0.30
    want = norm_handle_strict(expected_handle)

    for attempt in range(6):
        elements = screen.elements()
        _check_youtube_signin_block(elements)
        _check_worker_environment(worker, elements)
        channel = poster._channel_in(elements, height)
        view_channels = [
            e
            for e in filter_app_elements(elements)
            if e.enabled and e.says("View channel") and e.bounds[1] < height * 0.60
        ]
        view_channel = next((e for e in view_channels if e.clickable), None)
        header_bottom = max((e.bounds[3] for e in view_channels), default=height * 0.30)
        yt_handle = _extract_youtube_handle_robust(
            [e for e in elements if e.bounds[1] < header_bottom],
            height,
            expected_handle=want,
        )
        if yt_handle is not None:
            break
        if (channel is not None or view_channel is not None) and attempt >= 1:
            break
        if (channel is not None or view_channel is not None) and attempt == 0:
            # Give You tab one brief settle read for @handle hydration before navigating to View channel.
            if driver is not None and hasattr(driver, "sleep"):
                driver.sleep(1.0)
            continue
        clear_dialog = getattr(poster, "_clear_dialog", None)
        if callable(clear_dialog) and clear_dialog(elements):
            continue
        if driver is not None and hasattr(driver, "sleep"):
            driver.sleep(5.0)
        if attempt in (1, 3):
            try:
                poster._open_you()
            except RuntimeError as exc:
                from ..ui import _is_fatal_guard_error

                if _is_fatal_guard_error(exc):
                    raise

    yt_handle_from_ocr = False
    if yt_handle is None and (channel is not None or view_channel is not None):
        if view_channel is not None and driver is not None and driver.safe_tap(view_channel):
            driver.sleep(1.5)
            raw_current = screen.elements()
            _check_worker_environment(worker, raw_current)
            current = filter_app_elements(raw_current)
            if not any(e.says("View channel") for e in current):
                fatal_abort = False
                try:
                    a11y_current = [e for e in current if e.resource_id != "vision:ocr"]
                    a11y_handle = (
                        _extract_youtube_handle_robust(a11y_current, height, expected_handle="")
                        if any(e.says("Edit channel") for e in a11y_current)
                        else None
                    )
                    if a11y_handle is not None:
                        yt_handle = a11y_handle
                        yt_handle_from_ocr = False
                    elif hasattr(worker, "_with_optional_ocr"):
                        yt_handle, _, _used_ocr = worker._with_optional_ocr(
                            lambda els: _extract_youtube_handle_robust(els, height, expected_handle=want)
                            if (any(e.says("Edit channel") for e in els) or any(e.says("Edit channel") for e in current))
                            else None,
                        )
                        yt_handle_from_ocr = bool(yt_handle) and bool(_used_ocr)
                    elif any(e.says("Edit channel") for e in current):
                        yt_handle = _extract_youtube_handle_robust(current, height, expected_handle=want)
                        yt_handle_from_ocr = False
                except BaseException as exc:
                    from ..ui import _is_fatal_guard_error

                    if _is_fatal_guard_error(exc):
                        fatal_abort = True
                    raise
                finally:
                    if not fatal_abort:
                        screen.press_back()
                        driver.sleep(1.0)
                elements = screen.elements()
                if any(e.says("Edit channel") for e in filter_app_elements(elements)):
                    screen.press_back()
                    driver.sleep(0.8)
                    elements = screen.elements()
                _check_worker_environment(worker, elements)
        ocr_near_miss = False
        if yt_handle is not None and yt_handle_from_ocr and want:
            got_norm = norm_handle_strict(yt_handle)
            if got_norm and got_norm != want:
                from difflib import SequenceMatcher

                ocr_near_miss = SequenceMatcher(None, got_norm, want).ratio() >= 0.75
        if (yt_handle is None or ocr_near_miss) and hasattr(worker, "_with_optional_ocr"):
            you_handle, _, _ = worker._with_optional_ocr(
                lambda els: _extract_youtube_handle_robust(
                    [e for e in els if e.bounds[1] < header_bottom],
                    height,
                    expected_handle=want,
                ),
            )
            if you_handle is not None and (
                yt_handle is None or (want and norm_handle_strict(you_handle) == want)
            ):
                yt_handle = you_handle
        if yt_handle is None and driver is not None and hasattr(driver, "safe_tap"):
            # Read-only last fallback: inspect ONLY the active channel handle in Accounts sheet, then close with Back.
            accounts_btn = next(
                (
                    e
                    for e in filter_app_elements(elements)
                    if e.enabled
                    and e.clickable
                    and e.bounds[1] < height * 0.65
                    and (e.says("Accounts") or e.says("Switch account"))
                ),
                None,
            )
            if accounts_btn is not None and driver.safe_tap(accounts_btn):
                driver.sleep(1.2)
                fatal_abort = False
                try:
                    raw_sheet = screen.elements()
                    _check_worker_environment(worker, raw_sheet)
                    sheet_els = filter_app_elements(raw_sheet)
                    other_y = min(
                        (
                            e.bounds[1]
                            for e in sheet_els
                            if "other account" in (e.text or e.desc or "").lower()
                        ),
                        default=None,
                    )
                    handle_els = [
                        e
                        for e in sheet_els
                        if e.resource_id.endswith(":id/channel_handle")
                        and strip_bidi(e.text or e.desc).strip().startswith("@")
                        and (other_y is None or e.bounds[1] < other_y)
                    ]
                    if len(handle_els) == 1:
                        yt_handle = strip_bidi(handle_els[0].text or handle_els[0].desc).strip()
                    elif len(handle_els) > 1:
                        marked = [e for e in handle_els if e.selected or e.checked]
                        if len(marked) == 1:
                            yt_handle = strip_bidi(marked[0].text or marked[0].desc).strip()
                except BaseException as exc:
                    from ..ui import _is_fatal_guard_error

                    if _is_fatal_guard_error(exc):
                        fatal_abort = True
                    raise
                finally:
                    if not fatal_abort:
                        screen.press_back()
                        driver.sleep(0.8)
                elements = screen.elements()
                _check_worker_environment(worker, elements)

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
    driver = getattr(worker, "driver", None)
    emit_fn = getattr(driver, "emit", None)
    brand_id = str(getattr(spec, "brand_id", "") or "").strip()
    platform = str(getattr(spec, "platform", "") or "").strip().lower()

    def _emit_probe_guard(ok: bool, *, expected: str = "", actual: str | None = None, reason: str = "", detail: str = "") -> None:
        if not callable(emit_fn):
            return
        try:
            emit_fn({
                "t": "guard_ok" if ok else "guard_fail",
                "brand_id": brand_id,
                "user": expected_user,
                "app": platform,
                "platform": platform,
                "expected_handle": expected,
                "actual_handle": actual,
                "source": "probe_device",
                "reason": reason,
                "detail": detail,
            })
        except Exception:  # noqa: BLE001
            pass

    if platform not in PINNED_HANDLES:
        _emit_probe_guard(False, reason="unsupported_platform", detail=f"unsupported probe platform: {platform!r}")
        raise SessionCutoff("account_guard", f"unsupported probe platform: {platform!r}")

    spec_user = getattr(spec, "user", None)
    if spec_user != expected_user:
        detail = f"probe account verification requires User {expected_user}, got {spec_user!r}"
        _emit_probe_guard(False, reason="wrong_space", detail=detail)
        raise SessionCutoff("account_guard", detail)

    from . import brand_files as _bf

    brand_handle = _bf.brand_expected_handle(brand_id, platform) if brand_id else ""
    want = norm_handle_strict(expected_handle or getattr(spec, "account_handle", "") or brand_handle or "")
    if not want:
        _emit_probe_guard(False, reason="missing_expected_handle", detail="expected probe account handle is empty")
        raise SessionCutoff("account_guard", "expected probe account handle is empty")
    if brand_handle and not expected_handle and norm_handle_strict(brand_handle) != want:
        detail = f"probe handle @{want} disagrees with brand file @{norm_handle_strict(brand_handle)}"
        _emit_probe_guard(False, expected=norm_handle_strict(brand_handle), actual=f"@{want}", reason="spec_handle_mismatch", detail=detail)
        raise SessionCutoff("account_guard", detail)

    phone = getattr(worker, "phone", None) or getattr(getattr(worker, "driver", None), "phone", None)
    if phone is not None and hasattr(phone, "shell"):
        active_raw = str(phone.shell("am get-current-user") or "").strip()
        if not active_raw.isdigit():
            if isinstance(phone, adb_mod.AdbPhone):
                _emit_probe_guard(False, expected=want, reason="wrong_android_user", detail="Android user is unreadable")
                raise SessionCutoff("user_guard", "Android user is unreadable")
        elif int(active_raw) != expected_user:
            detail = f"expected Android User {expected_user}, active user is {active_raw}"
            _emit_probe_guard(False, expected=want, reason="wrong_android_user", detail=detail)
            raise SessionCutoff("user_guard", detail)

    _check_worker_environment(worker)

    if platform == "instagram":
        handle, profile_els, used_identity_only = _read_instagram_identity_only(worker, expected_handle=want)
        if norm_handle_strict(handle or "") != want:
            _emit_probe_guard(False, expected=want, actual=handle, reason="wrong_account", detail="could not verify the exact vtubers account")
            raise SessionCutoff("account_guard", "could not verify the exact vtubers account")
        _emit_probe_guard(True, expected=want, actual=str(handle), reason="ok")
        if return_to_feed and used_identity_only and profile_els is not None:
            _call_back_to_feed(worker.poster, initial_elements=profile_els)
        return str(handle)

    if platform == "youtube":
        handle, you_els, used_identity_only = _read_youtube_identity_only(worker, expected_handle=want)
        if norm_handle_strict(handle or "") != want:
            _emit_probe_guard(False, expected=want, actual=handle, reason="wrong_account", detail="could not verify the exact vtubers account")
            raise SessionCutoff("account_guard", "could not verify the exact vtubers account")
        _emit_probe_guard(True, expected=want, actual=str(handle), reason="ok")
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
    handle, _tt_els, _used = _read_tiktok_identity_only(worker, expected_handle=want)
    if norm_handle_strict(handle or "") != want:
        _emit_probe_guard(False, expected=want, actual=handle, reason="wrong_account", detail="could not verify the exact vtubers account")
        raise SessionCutoff("account_guard", "could not verify the exact vtubers account")
    _emit_probe_guard(True, expected=want, actual=str(handle), reason="ok")
    if return_to_feed and hasattr(worker, "_return_to_foryou"):
        worker._return_to_foryou()
    return str(handle)

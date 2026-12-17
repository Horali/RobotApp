"""Reading the screen and touching it (PLAN §6.2).

uiautomator2 is attached only while a screen must be read, and detached between steps. Buttons are found by
text or description first (TikTok's resource-ids are scrambled and change with every version), then by a
resource-id learned for this app version. Every step waits for a signature — a few texts that must be on the
next screen — instead of sleeping a fixed time.

Taps land on a random point inside the element, and typing has human timing. Passwords are typed here, through
the uiautomator2 connection, and never through `adb shell input text` (§5.1).
"""

from __future__ import annotations

import random
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Protocol

from .human import Humanizer, KeystrokeStep, SwipePlan
from .log import Secret
from .window import WindowGuard


@dataclass
class Element:
    text: str = ""
    desc: str = ""
    resource_id: str = ""
    bounds: tuple[int, int, int, int] = (0, 0, 0, 0)
    enabled: bool = True
    clickable: bool = False
    selected: bool = False
    checked: bool = False
    package: str = ""

    @property
    def center(self) -> tuple[int, int]:
        x1, y1, x2, y2 = self.bounds
        return (x1 + x2) // 2, (y1 + y2) // 2

    @property
    def area(self) -> int:
        x1, y1, x2, y2 = self.bounds
        return max(0, x2 - x1) * max(0, y2 - y1)

    def matches(self, needle: str) -> bool:
        needle = needle.lower()
        return needle in self.text.lower() or needle in self.desc.lower() or needle == self.resource_id

    def says(self, label: str) -> bool:
        """Exact label, ignoring case, spaces and the curly apostrophe: for buttons like "Post" that
        are also words. Android prints permission buttons as "DON'T ALLOW" (all caps, U+2019)."""
        label = label.strip().lower().replace("\u2019", "'")
        text = self.text.strip().lower().replace("\u2019", "'")
        desc = self.desc.strip().lower().replace("\u2019", "'")
        return text == label or desc == label


@dataclass
class Signature:
    """What must be on screen for a step to be considered reached.

    `any_of` and `all_of` are substrings of all the screen text. `none_of` is the opposite proof: exact
    labels of the app's own elements (never the status bar or the nav bar) that mean "this is another
    screen". 2026-12-12: the editor signature matched the For You feed because every feed video says
    "Sound: ...", so a failed route looked like a reached editor and the post stopped one step later.
    """

    name: str
    any_of: tuple[str, ...] = ()
    all_of: tuple[str, ...] = ()
    none_of: tuple[str, ...] = ()

    def matches(self, elements: list[Element]) -> bool:
        app_elements = [e for e in elements if not is_system_ui(e)]
        haystack = " \u241f ".join(f"{e.text} \u241f {e.desc}" for e in app_elements).lower()
        if self.all_of and not all(needle.lower() in haystack for needle in self.all_of):
            return False
        if self.any_of and not any(needle.lower() in haystack for needle in self.any_of):
            return False
        if self.none_of and self._shows_other_screen(app_elements):
            return False
        return True

    def _shows_other_screen(self, elements: list[Element]) -> bool:
        for element in elements:
            if is_system_ui(element):
                continue
            if any(element.says(label) for label in self.none_of):
                return True
        return False


class ScreenTimeout(RuntimeError):
    pass


class FocusLostError(RuntimeError):
    """Raised when a text input loses focus (e.g. stolen by an ANR popup) and needs field re-tap."""


def _is_focus_error(exc: Exception) -> bool:
    name = type(exc).__name__.lower()
    msg = str(exc).lower()
    return (
        isinstance(exc, FocusLostError)
        or "uiobjectnotfound" in name
        or "focused=true" in msg
        or "no focused" in msg
        or "selector [focused" in msg
    )


class Screen(Protocol):
    def elements(self) -> list[Element]: ...
    def tap(self, element: Element) -> None: ...
    def long_press(self, element: Element) -> None: ...
    def type_text(self, text: str, min_ms: int = 40, max_ms: int = 110, index: int = 0) -> None: ...
    def type_secret(self, secret: Secret, index: int = 1) -> None: ...
    def set_text(self, text: str) -> None: ...
    def clear_field(self) -> None: ...
    def press_back(self) -> None: ...
    def swipe_up(self) -> None: ...
    def drag(self, x1: int, y1: int, x2: int, y2: int, steps: int = 20) -> None: ...
    def screenshot(self, path: Path) -> None: ...
    def size(self) -> tuple[int, int]: ...
    def clipboard(self) -> str | None: ...
    def focused_text(self) -> str | None: ...
    def dump_xml(self) -> str: ...


def jitter(low_ms: int, high_ms: int) -> None:
    mean = (low_ms + high_ms) / 2.0
    sigma = max(1.0, (high_ms - low_ms) / 4.0)
    ms = max(float(low_ms), min(float(high_ms), random.gauss(mean, sigma)))
    time.sleep(ms / 1000.0)


# Only labels no app uses for itself: Instagram's own tab is "Home" and app headers say "Back".
_NAV_BUTTONS = ("overview", "recents", "recent apps")


def is_system_nav(e: Element) -> bool:
    """Android's own nav bar / status bar (Overview, Home, Back): never a target for the robot."""
    if e.resource_id.startswith("com.android.systemui:"):
        return True
    return (e.desc or "").strip().lower() in _NAV_BUTTONS and not (e.text or "").strip()


def is_system_ui(e: Element) -> bool:
    """True for Android SystemUI chrome and status-bar notification icons (never app screen content)."""
    if (e.package or "") == "com.android.systemui":
        return True
    if (e.resource_id or "").startswith("com.android.systemui:"):
        return True
    if " notification:" in f"{e.text} {e.desc}".lower():
        return True
    return is_system_nav(e)


ATTACH_TIMEOUT = 60.0   # one uiautomator2 attach; a healthy one takes 2-10 s
DUMP_TIMEOUT = 45.0     # one screen read; a healthy one takes under 3 s
ACTION_TIMEOUT = 30.0   # one UI RPC (tap, type, swipe, screenshot); prevents indefinite hangs


def _within(seconds: float, fn, what: str):
    """Run `fn` with a hard time limit: a hang raises TimeoutError instead of freezing the sitting."""
    import threading

    box: dict = {}

    def run() -> None:
        try:
            box["value"] = fn()
        except BaseException as exc:  # noqa: BLE001 - handed back to the caller
            box["error"] = exc

    worker = threading.Thread(target=run, daemon=True)
    worker.start()
    worker.join(seconds)
    if worker.is_alive():
        raise TimeoutError(f"{what} took more than {seconds:.0f} s (a system pop-up may block the screen)")
    if "error" in box:
        raise box["error"]
    return box.get("value")


def _attach(u2, serial: str):
    device = u2.connect(serial)
    device.window_size()   # makes the server answer once, so a dead server fails here
    return device


def _close_popups_adb(serial: str, *, guard: WindowGuard | None = None, phone=None) -> None:
    """Close system pop-ups with plain adb (works when uiautomator2 is stuck behind them)."""
    try:
        if phone is None:
            from .adb import AdbPhone
            from .config import Settings

            settings = Settings.load()
            phone = AdbPhone(
                settings.adb,
                serial,
                guard=guard,
                usb_serial=settings.usb_serial,
                configured_serial=settings.serial,
            )
        phone.close_system_dialogs()
    except Exception as exc:  # noqa: BLE001 - best effort; the next attach tells whether it helped
        from .adb import _is_fatal_adb_guard

        if _is_fatal_adb_guard(exc):
            raise


def _force_stop_xos_launcher(serial: str, *, guard: WindowGuard | None = None, phone=None) -> None:
    """Best-effort force-stop of Infinix XOS Launcher in a secondary robot space (never User 0 or 999)."""
    try:
        if phone is None:
            if not serial or serial.startswith("fake"):
                return
            from .adb import AdbPhone, XOS_LAUNCHER_PACKAGE, _read_active_user
            from .config import Settings

            settings = Settings.load()
            phone = AdbPhone(
                settings.adb,
                serial,
                guard=guard,
                usb_serial=settings.usb_serial,
                configured_serial=settings.serial,
            )
        else:
            from .adb import XOS_LAUNCHER_PACKAGE, _read_active_user
        cur_user = _read_active_user(phone)
        if cur_user is None or cur_user <= 0 or cur_user == 999:
            return
        phone.shell(f"am force-stop --user {cur_user} {XOS_LAUNCHER_PACKAGE}", timeout=10)
    except Exception as exc:  # noqa: BLE001 - best effort only
        from .adb import _is_fatal_adb_guard

        if _is_fatal_adb_guard(exc):
            raise


_BOUNDS_RE = re.compile(r"\[(-?\d+),(-?\d+)\]\[(-?\d+),(-?\d+)\]")


def parse_hierarchy_xml(xml: str) -> list[Element]:
    """A uiautomator hierarchy dump (`<hierarchy><node …/>…`) as elements, the same way a live read gives them."""
    import xml.etree.ElementTree as ET

    root = ET.fromstring(xml)
    out: list[Element] = []
    for node in root.iter("node"):
        bounds = (0, 0, 0, 0)
        m = _BOUNDS_RE.match(node.get("bounds", ""))
        if m:
            bounds = tuple(int(v) for v in m.groups())  # type: ignore[assignment]
        out.append(
            Element(
                text=node.get("text", ""),
                desc=node.get("content-desc", ""),
                resource_id=node.get("resource-id", ""),
                bounds=bounds,  # type: ignore[arg-type]
                enabled=node.get("enabled", "true") == "true",
                clickable=node.get("clickable", "false") == "true",
                selected=node.get("selected", "false") == "true",
                checked=node.get("checked", "false") == "true",
                package=node.get("package", ""),
            )
        )
    return out


def _maybe_create_input_driver(serial: str, guard: WindowGuard | None, *, phone=None):
    """Best-effort creation of the /dev/uhid InputDriver; returns None if unavailable on this host/phone."""
    try:
        from .input_driver import InputDriver

        return InputDriver.for_serial(serial, guard=guard, phone=phone)
    except Exception:  # noqa: BLE001 - graceful fallback to u2 if binary/uhid unavailable
        return None


def load_xml_fixture(path: str | Path) -> list[Element]:
    """A saved hierarchy dump (an incident's `hierarchy.xml`) as elements, for replay tests.

    `utf-8-sig`: Windows editors like to put a BOM in front, and ElementTree refuses one.
    """
    return parse_hierarchy_xml(Path(path).read_text(encoding="utf-8-sig"))


def _is_fatal_guard_error(exc: BaseException) -> bool:
    """True for safety, window, lock, CAPTCHA, link-loss, or publish-state guards that must never be swallowed."""
    from .adb import AdbLinkLostError
    from .errors import AbortPost, NeedsCode, NeedsHuman, NonRecoverableStop, StepFailed
    from .window import LockHeld, OutsideWindow

    if isinstance(
        exc,
        (
            KeyboardInterrupt,
            SystemExit,
            OutsideWindow,
            LockHeld,
            NeedsHuman,
            NonRecoverableStop,
            AdbLinkLostError,
            AbortPost,
            StepFailed,
            NeedsCode,
        ),
    ):
        return True
    if type(exc).__name__ == "PossiblePublish":
        return True
    return bool(getattr(exc, "reason_code", ""))


class U2Screen:
    """The real screen, through uiautomator2 for reads and an optional /dev/uhid InputDriver for touches."""

    def __init__(
        self,
        device,
        guard: WindowGuard | None = None,
        *,
        serial: str = "",
        input_driver=None,
        phone=None,
    ) -> None:
        self.device = device
        self.guard = guard or WindowGuard()
        self.serial = serial or str(getattr(phone, "serial", "") or "")
        self.phone = phone
        self.input_driver = input_driver
        self.last_xml = ""   # the last dump, so an incident bundle needs no second read
        self.last_frame = None
        self._last_frame_ts = 0.0
        self._last_frame_xml = ""
        self.human = Humanizer()
        self._attached = True
        self._cached_size: tuple[int, int] | None = None
        self._in_anr_heal = False

    def _sync_input_driver(self, target_serial: str) -> None:
        if self.input_driver is not None and target_serial and getattr(self.input_driver, "serial", None) != target_serial:
            try:
                self.input_driver.close()
            except Exception:  # noqa: BLE001
                pass
            self.input_driver.serial = target_serial

    def _is_transient_u2_error(self, exc: BaseException) -> bool:
        """True for recoverable uiautomator2 HTTP / adbutils / ADB hiccups (never control-stop guards)."""
        import http.client
        import socket

        if _is_fatal_guard_error(exc) or isinstance(exc, (ScreenTimeout, FocusLostError)):
            return False
        name = type(exc).__name__.lower()
        if name in ("uiobjectnotfounderror", "objectnotfounderror"):
            return False
        if isinstance(exc, (http.client.HTTPException, ConnectionError, TimeoutError, socket.timeout, EOFError)):
            return True
        mod = (getattr(type(exc), "__module__", "") or "").lower()
        if mod.startswith(("uiautomator2", "adbutils", "urllib3", "requests", "http.client")):
            return True
        msg = str(exc).lower()
        if "device" in msg and "not found" in msg:
            return True
        return any(
            tok in name or tok in msg
            for tok in (
                "remotedisconnected",
                "remote end closed",
                "badstatusline",
                "incompleteread",
                "connectionreset",
                "connectionaborted",
                "connectionrefused",
                "broken pipe",
                "protocolerror",
                "httperror",
                "uiautomation",
                "uiautomator",
                "atx",
                "adberror",
                "adbtimeout",
                "device offline",
                "error: closed",
                "timed out",
                "read timed out",
                "eof",
            )
        )

    def _relink_phone_transport(self) -> bool:
        if self.phone is None:
            return False
        relink_rounds = getattr(self.phone, "_relink_rounds", None)
        if callable(relink_rounds):
            try:
                return bool(relink_rounds())
            except Exception as exc:  # noqa: BLE001
                if _is_fatal_guard_error(exc):
                    raise
                return False
        relink = getattr(self.phone, "_relink", None)
        if callable(relink):
            try:
                return bool(relink())
            except Exception as exc:  # noqa: BLE001
                if _is_fatal_guard_error(exc):
                    raise
                return False
        return False

    def _rebind_u2(self, *, force: bool = True, relink_phone: bool = True) -> bool:
        """Re-attach uiautomator2 cleanly after RemoteDisconnected or ADB/mDNS transport change.

        Never mutates `self.serial` until the new device attachment succeeds, so a transient failure
        never permanently poisons future rebind attempts.
        """
        import logging

        self.guard.check("rebind uiautomator2")
        logger = logging.getLogger("robotapp")
        old_serial = self.serial
        relinked = False
        if relink_phone and self.phone is not None:
            is_online = True
            online_fn = getattr(self.phone, "online", None)
            if callable(online_fn):
                try:
                    is_online = bool(online_fn())
                except Exception as exc:  # noqa: BLE001
                    if _is_fatal_guard_error(exc):
                        raise
                    is_online = False
            if not is_online:
                relinked = self._relink_phone_transport()

        target = str(getattr(self.phone, "serial", "") or self.serial or "")
        if not force and target == old_serial:
            return True

        dev_mod = getattr(type(self.device), "__module__", "")
        is_real_u2 = dev_mod.startswith("uiautomator2")

        stopper = getattr(self.device, "stop_uiautomator", None)
        if callable(stopper):
            try:
                stopper(wait=False)
            except Exception as exc:  # noqa: BLE001
                if _is_fatal_guard_error(exc):
                    raise

        if is_real_u2 and target:
            import uiautomator2 as u2

            for try_idx in (0, 1):
                self.guard.check("rebind uiautomator2")
                try:
                    new_dev = _within(ATTACH_TIMEOUT, lambda s=target: _attach(u2, s), "uiautomator2 rebind")
                    self.device = new_dev
                    self.serial = target
                    self._attached = True
                    self._sync_input_driver(target)
                    if target != old_serial:
                        logger.info("u2 screen rebound from %s to %s", old_serial, target)
                    else:
                        logger.info("u2 screen rebound on %s after disconnect", target)
                    return True
                except Exception as exc:  # noqa: BLE001
                    if _is_fatal_guard_error(exc):
                        raise
                    logger.warning("u2 screen rebind to %s failed (try %d): %s", target, try_idx + 1, exc)
                    if try_idx == 0 and relink_phone and not relinked:
                        relinked = self._relink_phone_transport()
                        new_target = str(getattr(self.phone, "serial", "") or target)
                        if relinked or new_target != target:
                            target = new_target
                            continue
                    return False
            return False

        # Non-u2 / test-stub device path: run reset/start hooks if available and commit synced serial.
        recovered = False
        for hook_name in ("reset_uiautomator", "start_uiautomator"):
            hook = getattr(self.device, hook_name, None)
            if callable(hook):
                try:
                    _within(ATTACH_TIMEOUT, hook, f"uiautomator2 {hook_name}")
                    recovered = True
                    break
                except Exception as exc:  # noqa: BLE001
                    if _is_fatal_guard_error(exc):
                        raise
                    logger.warning("u2 stub %s failed: %s", hook_name, exc)
        if not recovered and relink_phone and not relinked:
            relinked = self._relink_phone_transport()
            target = str(getattr(self.phone, "serial", "") or target)
        if target and target != old_serial:
            self.serial = target
            self._sync_input_driver(target)
            recovered = True
        if recovered or relinked:
            self._attached = True
            return True
        return False

    def _sync_serial(self) -> str:
        """Keep `self.serial`, `self.device`, and `input_driver.serial` in sync if `phone._relink()` switched transport."""
        live = str(getattr(self.phone, "serial", "") or "")
        if live and live != self.serial:
            dev_mod = getattr(type(self.device), "__module__", "")
            if dev_mod.startswith("uiautomator2"):
                self._rebind_u2(force=True, relink_phone=False)
            else:
                self.serial = live
                self._sync_input_driver(live)
        return self.serial

    def _run_u2_op(self, op, *, retries: int = 1, retry_sleep_s: float = 0.5):
        """Run a uiautomator2 operation with `_ensure_attached` inside the recovery loop."""
        for attempt in range(retries + 1):
            try:
                self._ensure_attached()
                return op()
            except Exception as exc:  # noqa: BLE001
                if attempt >= retries or not self._is_transient_u2_error(exc):
                    raise
                if not self._rebind_u2(force=True, relink_phone=True):
                    raise
                time.sleep(retry_sleep_s)
        raise AssertionError("unreachable")

    @classmethod
    def connect(
        cls,
        serial: str,
        guard: WindowGuard | None = None,
        attempts: int = 3,
        *,
        input_driver=None,
        use_uhid: bool = True,
        phone=None,
    ) -> "U2Screen":
        """Attach uiautomator2, retrying the first start, and optionally bind a /dev/uhid InputDriver."""
        import uiautomator2 as u2  # imported here so tests and the FakePhone never need it

        last: Exception | None = None
        active_serial = serial
        for attempt in range(attempts):
            if guard is not None:
                guard.check("attach uiautomator2")
            try:
                # 2026-11-30: with a USB chooser / launcher ANR box in front, this attach hung 10+ min
                # with no error. A hard limit turns the hang into a retry (after closing pop-ups).
                device = _within(ATTACH_TIMEOUT, lambda s=active_serial: _attach(u2, s), "uiautomator2 attach")
                drv = input_driver
                if drv is not None and active_serial and getattr(drv, "serial", None) != active_serial:
                    try:
                        drv.close()
                    except Exception:  # noqa: BLE001
                        pass
                    drv.serial = active_serial
                if drv is None and use_uhid:
                    drv = _maybe_create_input_driver(active_serial, guard, phone=phone)
                screen = cls(device, guard, serial=active_serial, input_driver=drv, phone=phone)
                try:
                    screen._cached_size = screen.size()
                except Exception as exc:  # noqa: BLE001
                    if _is_fatal_guard_error(exc):
                        raise
                return screen
            except Exception as exc:  # noqa: BLE001 - retried, then raised
                if _is_fatal_guard_error(exc):
                    raise
                last = exc
                if attempt + 1 < attempts:
                    if phone is not None:
                        relinker = getattr(phone, "_relink_rounds", None) or getattr(phone, "_relink", None)
                        if callable(relinker):
                            try:
                                if relinker():
                                    active_serial = phone.serial
                            except Exception as relink_exc:  # noqa: BLE001
                                if _is_fatal_guard_error(relink_exc):
                                    raise
                    _close_popups_adb(active_serial, guard=guard, phone=phone)
                    time.sleep(3.0)
        raise RuntimeError(f"uiautomator2 did not attach to {active_serial}: {last}")

    def _ensure_attached(self) -> None:
        """Lazily restart uiautomator2 after a detach() when a screen read or text action needs UI access."""
        self._sync_serial()
        if self._attached:
            return
        starter = getattr(self.device, "start_uiautomator", None)
        if callable(starter):
            _within(ATTACH_TIMEOUT, starter, "uiautomator2 reattach")
        self._attached = True

    def detach(self) -> None:
        """Stop uiautomator2's UiAutomation process so AccessibilityManager.isEnabled() returns false."""
        if not self._attached:
            return
        stopper = getattr(self.device, "stop_uiautomator", None)
        if callable(stopper):
            try:
                _within(15.0, lambda: stopper(wait=True), "uiautomator2 detach")
            except Exception:  # noqa: BLE001 - best effort; never crash a sitting on detach
                try:
                    stopper(wait=False)
                except Exception:  # noqa: BLE001
                    pass
        self._attached = False

    def close(self) -> None:
        """Detach uiautomator2 and destroy any active virtual UHID touch device."""
        self.detach()
        if self.input_driver is not None:
            closer = getattr(self.input_driver, "close", None)
            if callable(closer):
                try:
                    closer()
                except Exception:  # noqa: BLE001
                    pass

    def _restore_ime_after_send_keys(self) -> None:
        """Ensure uiautomator2's send_keys() never leaves AdbKeyboard set as the default IME."""
        setter = getattr(self.device, "set_input_ime", None)
        if callable(setter):
            try:
                _within(ACTION_TIMEOUT, lambda: setter(False), "restore stock IME")
            except Exception:  # noqa: BLE001
                pass

    def _invalidate_frame_cache(self) -> None:
        self.last_frame = None
        self._last_frame_ts = 0.0
        self._last_frame_xml = ""

    def _read_elements_once(self) -> list[Element]:
        self.guard.check("read the screen")
        self._invalidate_frame_cache()
        import xml.etree.ElementTree as ET

        xml = ""
        for attempt in range(3):
            try:
                self._ensure_attached()
                xml = _within(DUMP_TIMEOUT, self.device.dump_hierarchy, "screen read")
                break
            except ET.ParseError:
                return []
            except Exception as exc:  # noqa: BLE001 - u2 HTTP / adb / mDNS link can drop; rebind & retry
                if attempt >= 2 or not self._is_transient_u2_error(exc):
                    raise
                rebound = self._rebind_u2(force=True, relink_phone=True)
                if not rebound and attempt >= 1:
                    raise
                time.sleep(0.5 if rebound else 1.5)
        self.last_xml = xml or ""
        try:
            return parse_hierarchy_xml(self.last_xml)
        except ET.ParseError:
            return []

    @staticmethod
    def _shorts_ocr_y_range(els: list[Element]) -> tuple[float, float] | None:
        """Crop OCR to the Shorts metadata/rail band (40-94% height) on fullscreen YouTube Shorts."""
        if not els:
            return None
        ids = {e.resource_id.rsplit("/", 1)[-1] for e in els if e.resource_id}
        if not ({"reel_recycler", "reel_player_page_container"} <= ids):
            return None
        if ids & {"search_query", "search_edit_text", "tabs_bar_text_tab_view"}:
            return None
        reel_boxes = [
            e for e in els
            if e.area > 0 and e.resource_id.endswith((":id/reel_recycler", ":id/reel_player_page_container"))
        ]
        if reel_boxes and all(e.bounds[0] >= 250 and (e.bounds[2] - e.bounds[0]) <= 520 for e in reel_boxes):
            return None
        return (0.40, 0.94)

    def _ocr_elements(self, *, y_range: tuple[float, float] | None = None) -> list[Element]:
        """Run local RapidOCR on the current screen when accessibility omits text."""
        import logging
        import tempfile

        self.guard.check("OCR screen")
        try:
            from .vision_screen import capture_frame_adb, ocr_frame

            frame = None
            screencap_fn = getattr(self.phone, "screencap_bytes", None)
            if callable(screencap_fn):
                import cv2
                import numpy as np

                raw = screencap_fn()
                if raw:
                    arr = np.frombuffer(raw, dtype=np.uint8)
                    frame = cv2.imdecode(arr, cv2.IMREAD_COLOR)
            if frame is None:
                serial = self._sync_serial()
                adb_bin = getattr(self.phone, "adb", None)
                if adb_bin and serial:
                    frame, _, _ = capture_frame_adb(Path(str(adb_bin)), serial)
                else:
                    import cv2

                    with tempfile.TemporaryDirectory() as td:
                        shot = Path(td) / "ocr.png"
                        self.screenshot(shot)
                        frame = cv2.imread(str(shot))
            if frame is None:
                return []
            self.last_frame = frame
            self._last_frame_ts = time.monotonic()
            self._last_frame_xml = getattr(self, "last_xml", "")
            if y_range is not None:
                fh = int(frame.shape[0])
                y0 = max(0, min(fh - 1, int(round(fh * y_range[0]))))
                y1 = max(y0 + 1, min(fh, int(round(fh * y_range[1]))))
                ocr_els, _ = ocr_frame(frame[y0:y1, :], scale=1.0, min_score=0.40)
                return [
                    Element(
                        text=e.text,
                        desc=e.desc,
                        resource_id=e.resource_id,
                        bounds=(e.bounds[0], e.bounds[1] + y0, e.bounds[2], e.bounds[3] + y0),
                        enabled=e.enabled,
                        clickable=e.clickable,
                        selected=e.selected,
                        checked=e.checked,
                    )
                    for e in ocr_els
                ]
            ocr_els, _ = ocr_frame(frame, scale=0.75, min_score=0.40)
            return ocr_els
        except Exception as exc:  # noqa: BLE001 - OCR fallback must never crash a session
            if _is_fatal_guard_error(exc):
                raise
            logging.getLogger("robotapp").debug("u2 OCR fallback failed (%s): %s", type(exc).__name__, exc)
            return []

    def elements(self, *, force_ocr: bool = False) -> list[Element]:
        els = self._read_elements_once()
        if els and not self._in_anr_heal:
            self._in_anr_heal = True
            try:
                for _ in range(2):
                    healed = popups.auto_dismiss_system_popup(self, els, phone=self.phone)
                    if not healed:
                        break
                    if healed.startswith("android_xos_anr") and (self.serial or self.phone is not None):
                        _force_stop_xos_launcher(self.serial, guard=self.guard, phone=self.phone)
                    els = self._read_elements_once()
            finally:
                self._in_anr_heal = False
        if force_ocr:
            y_range = self._shorts_ocr_y_range(els)
            ocr_els = self._ocr_elements(y_range=y_range) if y_range is not None else self._ocr_elements()
            return [*els, *ocr_els]
        return els

    def dump_xml(self) -> str:
        """The last hierarchy dump, exactly as the phone printed it."""
        return self.last_xml

    def tap_xy(self, x: int, y: int, *, target_w: float = 120.0) -> None:
        """Tap raw screen coordinates via /dev/uhid InputDriver when available, else u2 click."""
        self.guard.check("tap the screen")
        self._invalidate_frame_cache()
        time.sleep(self.human.pre_tap_pause_s(x, y, target_w))
        if self.input_driver is not None:
            self._sync_serial()
            w, h = self.size()
            try:
                self.input_driver.tap(x, y, width=w, height=h)
                time.sleep(self.human.post_tap_pause_s())
                return
            except Exception as exc:  # noqa: BLE001 - fall back to u2 only before stroke dispatch
                if _is_fatal_guard_error(exc) or getattr(exc, "_stroke_dispatched", False):
                    raise
                import logging

                logging.getLogger("robotapp").warning("ui.tap_xy: InputDriver failed (%s); falling back to u2", exc)
        press_ms = self.human.tap_press_ms()
        def _do_tap() -> None:
            jsonrpc = getattr(self.device, "jsonrpc", None)
            if jsonrpc is not None and hasattr(jsonrpc, "click"):
                def _rpc_click() -> None:
                    try:
                        rx, ry = self.device.pos_rel2abs(x, y) if hasattr(self.device, "pos_rel2abs") else (x, y)
                        jsonrpc.click(rx, ry, press_ms)
                    except TypeError:
                        self.device.click(x, y)

                _within(ACTION_TIMEOUT, _rpc_click, "tap")
            else:
                _within(ACTION_TIMEOUT, lambda: self.device.click(x, y), "tap")
        # Rebind/attach BEFORE dispatching a touch, NEVER re-dispatch a tap after sending it
        # (protects Post/Share/Upload against double-press when a reply drops mid-click).
        self._run_u2_op(lambda: None, retries=1)
        try:
            _do_tap()
        except Exception as exc:  # noqa: BLE001
            if self._is_transient_u2_error(exc):
                try:
                    self._rebind_u2(force=True, relink_phone=True)
                except Exception as rebind_exc:  # noqa: BLE001
                    if _is_fatal_guard_error(rebind_exc):
                        raise
            raise
        time.sleep(self.human.post_tap_pause_s())

    def tap(self, element: Element) -> None:
        self.guard.check("tap the screen")
        if is_system_nav(element):
            # 2026-11-30: a "bottom-left tile" search picked the nav bar's Overview button and the
            # phone went to Recents mid-post. The robot uses press_back(), never the nav bar.
            import logging

            logging.getLogger("robotapp").warning("refused a tap on the system nav bar: %s", element.desc)
            return
        x, y = self.human.tap_point(element.bounds)
        target_w = float(max(1, element.bounds[2] - element.bounds[0]))
        self.tap_xy(x, y, target_w=target_w)

    def long_press(self, element: Element) -> None:
        self.guard.check("long-press the screen")
        self._invalidate_frame_cache()
        x, y = self.human.tap_point(element.bounds)
        if self.input_driver is not None:
            self._sync_serial()
            w, h = self.size()
            try:
                self.input_driver.long_press(x, y, width=w, height=h)
                jitter(400, 900)
                return
            except Exception as exc:  # noqa: BLE001
                if _is_fatal_guard_error(exc) or getattr(exc, "_stroke_dispatched", False):
                    raise
                import logging

                logging.getLogger("robotapp").warning("ui.long_press: InputDriver failed (%s); falling back to u2", exc)
        self._run_u2_op(lambda: None, retries=1)
        try:
            self._run_u2_op(lambda: _within(ACTION_TIMEOUT, lambda: self.device.long_click(x, y, 1.0), "long press"), retries=0)
        except Exception as exc:  # noqa: BLE001
            if self._is_transient_u2_error(exc):
                try:
                    self._rebind_u2(force=True, relink_phone=True)
                except Exception as rebind_exc:  # noqa: BLE001
                    if _is_fatal_guard_error(rebind_exc):
                        raise
            raise
        jitter(400, 900)

    def _pick_visible_editable(self, index: int):
        """Return the on-screen `EditText` at `index` when a ViewPager keeps off-screen copies alive."""
        try:
            edits = self.device(className="android.widget.EditText")
            raw_count = _within(ACTION_TIMEOUT, lambda: getattr(edits, "count", 0), "count text fields")
            if not (isinstance(raw_count, int) and not isinstance(raw_count, bool) and raw_count > 1):
                return None
            sw, sh = self.size()
            visible: list[tuple[int, object, bool]] = []
            diag: list[str] = []
            for i in range(min(raw_count, 8)):
                cand = self.device(className="android.widget.EditText", instance=i)
                info = _within(ACTION_TIMEOUT, lambda c=cand: c.info, "read text field info") or {}
                vb = info.get("visibleBounds") or info.get("bounds") or {}
                b = info.get("bounds") or vb
                on_screen = (
                    (int(vb.get("right", 0)) - int(vb.get("left", 0))) > 10
                    and (int(vb.get("bottom", 0)) - int(vb.get("top", 0))) > 10
                    and int(vb.get("right", 0)) > 0
                    and int(vb.get("left", 0)) < sw
                    and int(vb.get("bottom", 0)) > 0
                    and int(vb.get("top", 0)) < sh
                    and int(b.get("right", 0)) > 0
                    and int(b.get("left", 0)) < sw
                )
                foc = bool(info.get("focused", False))
                diag.append(
                    f"#{i}(foc={foc},on={on_screen},"
                    f"vb=({vb.get('left')},{vb.get('top')},{vb.get('right')},{vb.get('bottom')}),"
                    f"b=({b.get('left')},{b.get('top')},{b.get('right')},{b.get('bottom')}))"
                )
                if on_screen:
                    visible.append((i, cand, foc))
            picked = next((v for v in visible if v[2]), None) if index == 0 else None
            if picked is None and 0 <= index < len(visible):
                picked = visible[index]
            import logging

            logging.getLogger("robotapp").debug(
                "editable(%d): count=%d picked=%s edits=[%s]",
                index,
                raw_count,
                picked[0] if picked else None,
                ", ".join(diag),
            )
            return picked[1] if picked is not None else None
        except Exception:  # noqa: BLE001 - fakes without .count/.info fall through to selector lookup
            return None

    def _find_editable_without_fallback(self, index: int = 0):
        """Return an existing visible EditText at `index`, or None (never a blind focused=True proxy)."""
        visible_field = self._pick_visible_editable(index)
        if visible_field is not None:
            return visible_field
        if index == 0:
            try:
                focused_edit = self.device(className="android.widget.EditText", focused=True)
                if _within(ACTION_TIMEOUT, lambda: bool(getattr(focused_edit, "exists", False)), "check focused text field"):
                    return focused_edit
            except Exception:  # noqa: BLE001 - some builds have no such proxy
                pass
        try:
            field = self.device(className="android.widget.EditText", instance=index)
            if _within(ACTION_TIMEOUT, lambda: bool(getattr(field, "exists", False)), "check text field"):
                return field
        except Exception:  # noqa: BLE001 - some builds have no such proxy
            pass
        return None

    def _has_focused_node(self) -> bool:
        """True when Android currently reports an active [focused=True] accessibility node."""
        try:
            focused = self.device(focused=True)
            return bool(_within(ACTION_TIMEOUT, lambda: bool(getattr(focused, "exists", False)), "check focused node"))
        except Exception:  # noqa: BLE001
            return False

    def _tap_u2_field(self, field) -> bool:
        """Tap an EditText proxy to restore input focus (via InputDriver/u2 tap_xy, else field.click)."""
        try:
            info = _within(ACTION_TIMEOUT, lambda: getattr(field, "info", None), "read text field bounds") or {}
            if isinstance(info, dict):
                b = info.get("visibleBounds") or info.get("bounds") or {}
                left = int(b.get("left", 0))
                top = int(b.get("top", 0))
                right = int(b.get("right", 0))
                bottom = int(b.get("bottom", 0))
                if right > left and bottom > top:
                    self.tap_xy((left + right) // 2, (top + bottom) // 2, target_w=float(right - left))
                    return True
        except Exception as exc:  # noqa: BLE001
            if _is_fatal_guard_error(exc):
                raise
        click_fn = getattr(field, "click", None)
        if callable(click_fn):
            try:
                _within(ACTION_TIMEOUT, click_fn, "focus text field")
                return True
            except Exception as exc:  # noqa: BLE001
                if _is_fatal_guard_error(exc):
                    raise
        return False

    def _recover_text_focus(self, index: int = 0):
        """Self-heal lost input focus: auto-dismiss ANR/system popups via elements(), then re-tap visible EditText."""
        import logging

        try:
            self.elements()
        except Exception as exc:  # noqa: BLE001
            if _is_fatal_guard_error(exc):
                raise
        field = self._find_editable_without_fallback(index)
        if field is not None:
            if self._tap_u2_field(field):
                time.sleep(0.35)
                logging.getLogger("robotapp").info("self-heal: restored text focus on EditText[%d]", index)
            return self._find_editable_without_fallback(index) or field
        if self._has_focused_node():
            return self.device(focused=True)
        return None

    def _editable(self, index: int = 0):
        """The text field to type into: on-screen visible EditText, focused EditText (index=0), then index.

        In ViewPager tabs like TikTok's Phone | Email form, an off-screen page keeps EditText instance=0
        alive with focused=True and focusing it snaps the pager back to the wrong tab. Filtering out
        off-screen bounds avoids that while keeping index=1 password fields and unfocused forms intact.
        """
        found = self._find_editable_without_fallback(index)
        if found is not None:
            return found
        return self.device(focused=True)

    def _stream_keystrokes(self, field, steps: list[KeystrokeStep]) -> None:
        if not steps:
            return
        jsonrpc = getattr(self.device, "jsonrpc", None)
        if jsonrpc is not None and hasattr(jsonrpc, "setText") and hasattr(field, "selector"):
            if hasattr(field, "must_wait"):
                _within(ACTION_TIMEOUT, lambda: field.must_wait(timeout=3.0), "wait for text field")
            for step in steps:
                t0 = time.monotonic()
                if not step.buffer and hasattr(jsonrpc, "clearTextField"):
                    _within(ACTION_TIMEOUT, lambda s=field.selector: jsonrpc.clearTextField(s), "clear text field")
                else:
                    _within(ACTION_TIMEOUT, lambda s=field.selector, b=step.buffer: jsonrpc.setText(s, b), "type text")
                time.sleep(max(0.0, step.delay_s - (time.monotonic() - t0)))
            return
        for step in steps:
            t0 = time.monotonic()
            _within(ACTION_TIMEOUT, lambda b=step.buffer: field.set_text(b), "type text")
            time.sleep(max(0.0, step.delay_s - (time.monotonic() - t0)))

    def _write_with_self_heal(
        self,
        text: str,
        steps: list[KeystrokeStep],
        *,
        index: int = 0,
        label: str = "text",
        clear_before_send_keys: bool = True,
    ) -> None:
        """Stream keystrokes into EditText[index], self-healing stolen focus (e.g. ANR popup) before raising."""
        field = self._editable(index)
        try:
            self._stream_keystrokes(field, steps)
            return
        except Exception as exc:  # noqa: BLE001 - retry set_text / focus recovery before ADB send_keys
            if _is_fatal_guard_error(exc):
                raise

        direct_targets = []
        existing = self._find_editable_without_fallback(index)
        if existing is not None:
            direct_targets.append(existing)
        if self._has_focused_node():
            direct_targets.append(self.device(focused=True))
        for target_field in direct_targets:
            try:
                _within(ACTION_TIMEOUT, lambda tf=target_field: tf.set_text(text), f"set {label}")
                return
            except Exception as exc:  # noqa: BLE001
                if _is_fatal_guard_error(exc):
                    raise

        recovered = self._recover_text_focus(index)
        if recovered is not None:
            try:
                self._stream_keystrokes(recovered, steps)
                return
            except Exception as exc:  # noqa: BLE001
                if _is_fatal_guard_error(exc):
                    raise
            try:
                _within(ACTION_TIMEOUT, lambda tf=recovered: tf.set_text(text), f"set {label}")
                return
            except Exception as exc:  # noqa: BLE001
                if _is_fatal_guard_error(exc):
                    raise
            if self._has_focused_node():
                try:
                    _within(ACTION_TIMEOUT, lambda: self.device(focused=True).set_text(text), f"set {label}")
                    return
                except Exception as exc:  # noqa: BLE001
                    if _is_fatal_guard_error(exc):
                        raise

        if clear_before_send_keys and self._has_focused_node():
            try:
                _within(ACTION_TIMEOUT, lambda: self.device(focused=True).clear_text(), f"clear {label} field")
            except Exception as exc:  # noqa: BLE001
                if _is_fatal_guard_error(exc):
                    raise
        try:
            _within(ACTION_TIMEOUT, lambda: self.device.send_keys(text), f"send {label} keys")
        except TimeoutError:
            # A late system ANR popup can block FastInputIME/send_keys; dismiss popups and retry one atomic set_text.
            recovered_after = self._recover_text_focus(index)
            if recovered_after is not None:
                try:
                    _within(ACTION_TIMEOUT, lambda tf=recovered_after: tf.set_text(text), f"set {label}")
                    return
                except Exception as exc:  # noqa: BLE001
                    if _is_fatal_guard_error(exc):
                        raise
            raise
        except Exception as exc:  # noqa: BLE001
            if _is_focus_error(exc):
                raise FocusLostError(f"text field lost focus while writing {label}: {exc}") from exc
            raise
        finally:
            self._restore_ime_after_send_keys()

    def type_text(self, text: str, min_ms: int = 40, max_ms: int = 110, index: int = 0) -> None:
        """Gaussian per-character typing with digraph speedup into the EditText at `index`."""
        self.guard.check("type")
        if not text:
            return
        self._invalidate_frame_cache()
        mean_s = ((min_ms + max_ms) / 2.0) / 1000.0
        std_s = max(0.015, (max_ms - min_ms) / 4000.0)
        steps = self.human.plan_keystrokes(
            text, mean_s=mean_s, std_s=std_s, allow_typos=False, allow_thinking=False,
        )
        self._run_u2_op(
            lambda: self._write_with_self_heal(text, steps, index=index, label="text", clear_before_send_keys=True),
            retries=1,
        )

    def type_secret(self, secret: Secret, index: int = 1) -> None:
        """Human-speed Gaussian typing for passwords; the secret is dropped immediately after."""
        value = secret.reveal()
        self.guard.check("type")
        self._invalidate_frame_cache()
        steps: list[KeystrokeStep] = []
        try:
            steps = self.human.plan_keystrokes(
                value, mean_s=0.175, std_s=0.050, allow_typos=False, allow_thinking=False,
            )

            def _do_secret() -> None:
                field = self._editable(index)
                try:
                    _within(ACTION_TIMEOUT, field.clear_text, "clear password field")
                except Exception:  # noqa: BLE001 - an empty field may refuse a clear
                    pass
                self._write_with_self_heal(value, steps, index=index, label="password", clear_before_send_keys=False)

            self._run_u2_op(_do_secret, retries=1)
        finally:
            del steps
            del value

    def set_text(self, text: str) -> None:
        """Progressive humanized typing (Gaussian + digraphs + safe prose typos) into the field."""
        self.guard.check("type")
        if not text:
            return
        self._invalidate_frame_cache()
        steps = self.human.plan_keystrokes(text, allow_typos=True, allow_thinking=True)
        self._run_u2_op(
            lambda: self._write_with_self_heal(text, steps, index=0, label="text", clear_before_send_keys=True),
            retries=1,
        )
        jitter(220, 520)

    def clear_field(self, index: int = 0) -> None:
        """Clear the active or visible EditText, self-healing stolen focus instead of crashing on [focused=True]."""
        self.guard.check("clear text field")
        self._invalidate_frame_cache()

        def _do_clear() -> None:
            candidates = []
            if self._has_focused_node():
                candidates.append(self.device(focused=True))
            existing = self._find_editable_without_fallback(index)
            if existing is not None:
                candidates.append(existing)
            last_exc: Exception | None = None
            for target in candidates:
                try:
                    _within(ACTION_TIMEOUT, target.clear_text, "clear field")
                    return
                except Exception as exc:  # noqa: BLE001
                    if _is_fatal_guard_error(exc):
                        raise
                    last_exc = exc
            recovered = self._recover_text_focus(index)
            if recovered is not None:
                try:
                    _within(ACTION_TIMEOUT, recovered.clear_text, "clear field")
                    return
                except Exception as exc:  # noqa: BLE001
                    if _is_fatal_guard_error(exc):
                        raise
                    last_exc = exc
            if last_exc is not None and not _is_focus_error(last_exc):
                raise last_exc
            raise FocusLostError(f"no focused or visible text field to clear ({last_exc or 'missing focus'})")

        self._run_u2_op(_do_clear, retries=1)

    def press_back(self) -> None:
        self.guard.check("press back")
        self._invalidate_frame_cache()
        self._run_u2_op(lambda: None, retries=1)
        try:
            self._run_u2_op(lambda: _within(ACTION_TIMEOUT, lambda: self.device.press("back"), "press back"), retries=0)
        except Exception as exc:  # noqa: BLE001
            if self._is_transient_u2_error(exc):
                try:
                    self._rebind_u2(force=True, relink_phone=True)
                except Exception as rebind_exc:  # noqa: BLE001
                    if _is_fatal_guard_error(rebind_exc):
                        raise
            raise
        jitter(250, 600)

    def hide_keyboard(self) -> None:
        """Close the IME so the screen's own buttons (a bottom "Next") can be tapped."""
        self.guard.check("hide keyboard")
        self._invalidate_frame_cache()
        try:
            self._ensure_attached()
            _within(ACTION_TIMEOUT, self.device.hide_keyboard, "hide keyboard")
        except Exception as exc:  # noqa: BLE001 - Android refuses when no IME is up; not an error
            if _is_fatal_guard_error(exc):
                raise
        jitter(250, 600)

    def swipe_curve(self, plan: SwipePlan) -> None:
        """Execute a touch swipe via /dev/uhid InputDriver when available, else jsonrpc.swipePoints."""
        self.guard.check("swipe the screen")
        if not plan.points:
            return
        self._invalidate_frame_cache()
        if self.input_driver is not None:
            self._sync_serial()
            w, h = self.size()
            try:
                x0, y0 = plan.points[0]
                x1, y1 = plan.points[-1]
                self.input_driver.swipe((x0, y0), (x1, y1), width=w, height=h, duration_s=plan.duration_s)
                return
            except Exception as exc:  # noqa: BLE001 - fall back to u2 swipePoints only before stroke dispatch
                if _is_fatal_guard_error(exc) or getattr(exc, "_stroke_dispatched", False):
                    raise
                import logging

                logging.getLogger("robotapp").warning("ui.swipe_curve: InputDriver failed (%s); falling back to u2", exc)
        def _do_swipe() -> None:
            jsonrpc = getattr(self.device, "jsonrpc", None)
            if jsonrpc is not None and hasattr(jsonrpc, "swipePoints"):
                ppoints: list[int] = []
                rel2abs = getattr(self.device, "pos_rel2abs", None)
                for px, py in plan.points:
                    ax, ay = rel2abs(px, py) if callable(rel2abs) else (px, py)
                    ppoints.extend((int(ax), int(ay)))
                steps = max(2, int(plan.segment_steps))
                _within(ACTION_TIMEOUT, lambda: jsonrpc.swipePoints(ppoints, steps), "swipe")
                return
            x0, y0 = plan.points[0]
            x1, y1 = plan.points[-1]
            _within(ACTION_TIMEOUT, lambda: self.device.swipe(x0, y0, x1, y1, plan.duration_s), "swipe")

        self._run_u2_op(lambda: None, retries=1)
        try:
            self._run_u2_op(_do_swipe, retries=0)
        except Exception as exc:  # noqa: BLE001
            if self._is_transient_u2_error(exc):
                try:
                    self._rebind_u2(force=True, relink_phone=True)
                except Exception as rebind_exc:  # noqa: BLE001
                    if _is_fatal_guard_error(rebind_exc):
                        raise
            raise

    def swipe_up(self) -> None:
        self.guard.check("swipe the screen")
        self._invalidate_frame_cache()
        width, height = self.size()
        if self.input_driver is not None:
            self._sync_serial()
            try:
                self.input_driver.feed_swipe(width=width, height=height)
                jitter(900, 2600)
                return
            except Exception as exc:  # noqa: BLE001 - fall back to u2 only before stroke dispatch
                if _is_fatal_guard_error(exc) or getattr(exc, "_stroke_dispatched", False):
                    raise
                import logging

                logging.getLogger("robotapp").warning("ui.swipe_up: InputDriver failed (%s); falling back to u2", exc)
        self.swipe_curve(self.human.feed_swipe(width, height))
        jitter(900, 2600)

    def drag(self, x1: int, y1: int, x2: int, y2: int, steps: int = 20) -> None:
        """A controlled curved drag between two points: a wheel or a slider, where a full swipe is too coarse."""
        self.guard.check("type")
        self._invalidate_frame_cache()
        width, height = self.size()
        dur = max(0.25, steps / 10.0) * self.human.rng.uniform(0.88, 1.15)
        if self.input_driver is not None:
            self._sync_serial()
            try:
                self.input_driver.swipe((x1, y1), (x2, y2), width=width, height=height, duration_s=dur)
                jitter(400, 900)
                return
            except Exception as exc:  # noqa: BLE001 - fall back to u2 only before stroke dispatch
                if _is_fatal_guard_error(exc) or getattr(exc, "_stroke_dispatched", False):
                    raise
                import logging

                logging.getLogger("robotapp").warning("ui.drag: InputDriver failed (%s); falling back to u2", exc)
        plan = self.human.curve_swipe(
            (x1, y1),
            (x2, y2),
            width=width,
            height=height,
            sample_points=max(8, min(steps, 18)),
            duration_s=dur,
            arc_scale=0.025,
            offset_px=5.0,
            clamp_edges=False,
        )
        self.swipe_curve(plan)
        jitter(400, 900)

    def screenshot(self, path: Path) -> None:
        self.guard.check("take a screenshot")
        path.parent.mkdir(parents=True, exist_ok=True)
        self._run_u2_op(lambda: _within(ACTION_TIMEOUT, lambda: self.device.screenshot(str(path)), "screenshot"), retries=1)

    def size(self) -> tuple[int, int]:
        self.guard.check("read screen size")
        if self._cached_size is not None and not self._attached:
            return self._cached_size
        try:
            width, height = self._run_u2_op(
                lambda: _within(ACTION_TIMEOUT, self.device.window_size, "window size"),
                retries=1,
            )
            self._cached_size = (int(width), int(height))
            return self._cached_size
        except Exception as exc:  # noqa: BLE001
            if self._cached_size is not None and self._is_transient_u2_error(exc):
                return self._cached_size
            raise

    def clipboard(self) -> str | None:
        self.guard.check("read clipboard")
        self._ensure_attached()
        try:
            value = _within(ACTION_TIMEOUT, lambda: self.device.clipboard, "read clipboard")
            return str(value) if value else None
        except Exception as exc:  # noqa: BLE001 - the IME may not expose the clipboard
            if _is_fatal_guard_error(exc):
                raise
            return None

    def focused_text(self) -> str | None:
        """What the text field holds: the focused window's text, else the EditText's own.

        On Instagram the keyboard window takes the focus, so `focused=True` reports nothing even when
        the field is full; the EditText's own text is the reliable answer.
        """
        self.guard.check("read focused text")
        self._ensure_attached()
        try:
            info = _within(ACTION_TIMEOUT, lambda: self.device(focused=True).info, "read focused text")
            text = str(info.get("text") or "").strip()
            if text:
                return text
        except Exception as exc:  # noqa: BLE001 - no focused window at all
            if _is_fatal_guard_error(exc):
                raise
        try:
            field = self._editable(0)
            text = str(_within(ACTION_TIMEOUT, field.get_text, "read text field") or "").strip()
            return text or None
        except Exception as exc:  # noqa: BLE001
            if _is_fatal_guard_error(exc):
                raise
            return None


# Junk that pops over the screen the flow expects (2026-11-30: permission asks, Play's extra-files sheet,
# Instagram's templates sheet, "Not now" prompts). The rules live in `popups.json` next to this file since
# 2026-12-04 (self-healing Stage 2a/2b); `clear_blockers` below is the robot's single entry point.
# Imported here, after Element/Screen/is_system_nav exist: popups.py imports is_system_nav back.
from . import popups  # noqa: E402

_SAFE_DISMISS = popups.SAFE_DISMISS
_NEVER = popups.DENY_WORDS


def _label(e: Element) -> str:
    return ((e.text or "") + " " + (e.desc or "")).strip().lower().replace("’", "'")


def clear_blockers(screen: Screen, seen: list[Element], keep: tuple[str, ...] = (), *, platform: str | None = None,
                   allow_unknown_dismiss: bool = True, fallback_back: bool = False,
                   counts: dict[str, int] | None = None,
                   on_unknown: "Callable[[popups.UnknownDecision], None] | None" = None,
                   sleep: "Callable[[float], None] | None" = None) -> str | None:
    """Close one pop-up that covers the expected screen. Returns what was done, or None.

    `keep`: words the expected screen itself shows; a control with one of them is never tapped.
    `platform`: the app in front (`instagram`/`tiktok`/`youtube`); None keeps the old catch-all behaviour,
    which is why `yt_fullscreen_promo` only fires when the poster names its app.
    `fallback_back`: press Back when the dialog only offers publishing/destructive buttons.
    """
    return popups.clear_blockers(screen, seen, keep, platform=platform,
                                 allow_unknown_dismiss=allow_unknown_dismiss, fallback_back=fallback_back,
                                 counts=counts, sleep=time.sleep if sleep is None else sleep, on_unknown=on_unknown)



def wait_for(screen: Screen, signature: Signature, timeout_s: float = 45.0, poll_s: float = 1.0,
             clear: bool = True, platform: str | None = None) -> list[Element]:
    """Poll the screen with adaptive backoff until the signature matches. Raises ScreenTimeout with the texts it did see.

    After two misses in a row it clears one known pop-up (clear_blockers) before looking again.
    """
    deadline = time.monotonic() + timeout_s
    seen: list[Element] = []
    misses = 0
    step_idx = 0
    cap_poll = max(0.05, float(poll_s))
    backoff = (
        min(0.12, cap_poll),
        min(0.22, cap_poll),
        min(0.40, cap_poll),
        min(0.70, cap_poll),
        cap_poll,
    )
    keep = tuple(getattr(signature, "any_of", ()) or ()) + tuple(getattr(signature, "all_of", ()) or ())
    while time.monotonic() < deadline:
        seen = screen.elements()
        if signature.matches(seen):
            return seen
        misses += 1
        if clear and misses >= 2:
            try:
                done = clear_blockers(screen, seen, keep, platform=platform)
            except Exception as exc:  # noqa: BLE001 - clearing is best effort, never the reason a wait fails
                if _is_fatal_guard_error(exc):
                    raise
                done = None
            if done:
                import logging

                logging.getLogger(__name__).info("cleared a pop-up while waiting for %s: %s", signature.name, done)
                misses = 0
                step_idx = 0
                continue
        delay = backoff[min(step_idx, len(backoff) - 1)]
        step_idx += 1
        rem = deadline - time.monotonic()
        if rem > 0:
            time.sleep(min(delay, rem))
    texts = ", ".join(sorted({e.text or e.desc for e in seen if e.text or e.desc})[:12])
    raise ScreenTimeout(f"waited {timeout_s:.0f}s for '{signature.name}'; on screen: {texts or '(nothing readable)'}")


def find(elements: list[Element], needle: str) -> Element | None:
    for element in elements:
        if element.enabled and element.matches(needle):
            return element
    return None


def find_exact(elements: list[Element], label: str) -> Element | None:
    """A button whose whole label is `label` — used for Post/Share/Upload, where a substring is dangerous."""
    for element in elements:
        if element.enabled and element.says(label):
            return element
    return None

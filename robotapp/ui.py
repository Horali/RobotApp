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
from typing import Protocol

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
    """What must be on screen for a step to be considered reached (`any_of` and `all_of` are substrings)."""

    name: str
    any_of: tuple[str, ...] = ()
    all_of: tuple[str, ...] = ()

    def matches(self, elements: list[Element]) -> bool:
        haystack = " \u241f ".join(f"{e.text} \u241f {e.desc}" for e in elements).lower()
        if self.all_of and not all(needle.lower() in haystack for needle in self.all_of):
            return False
        if self.any_of and not any(needle.lower() in haystack for needle in self.any_of):
            return False
        return True


class ScreenTimeout(RuntimeError):
    pass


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


def jitter(low_ms: int, high_ms: int) -> None:
    time.sleep(random.uniform(low_ms, high_ms) / 1000.0)


# Only labels no app uses for itself: Instagram's own tab is "Home" and app headers say "Back".
_NAV_BUTTONS = ("overview", "recents", "recent apps")


def is_system_nav(e: Element) -> bool:
    """Android's own nav bar / status bar (Overview, Home, Back): never a target for the robot."""
    if e.resource_id.startswith("com.android.systemui:"):
        return True
    return (e.desc or "").strip().lower() in _NAV_BUTTONS and not (e.text or "").strip()


ATTACH_TIMEOUT = 60.0   # one uiautomator2 attach; a healthy one takes 2-10 s
DUMP_TIMEOUT = 45.0     # one screen read; a healthy one takes under 3 s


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


def _close_popups_adb(serial: str) -> None:
    """Close system pop-ups with plain adb (works when uiautomator2 is stuck behind them)."""
    try:
        from .adb import AdbPhone
        from .config import Settings

        AdbPhone(Settings.load().adb, serial).close_system_dialogs()
    except Exception:  # noqa: BLE001 - best effort; the next attach tells whether it helped
        pass


class U2Screen:
    """The real screen, through uiautomator2."""

    def __init__(self, device, guard: WindowGuard | None = None) -> None:
        self.device = device
        self.guard = guard or WindowGuard()

    @classmethod
    def connect(cls, serial: str, guard: WindowGuard | None = None, attempts: int = 3) -> "U2Screen":
        """Attach uiautomator2, retrying the first start.

        Measured 2026-11-21: the first attach right after a previous robot process ended can fail with
        "server quit unexpectedly / Timeout while connecting UiAutomation" while the old server is still
        shutting down; the very next attempt works. A post must not stop for that.
        """
        import uiautomator2 as u2  # imported here so tests and the FakePhone never need it

        last: Exception | None = None
        for attempt in range(attempts):
            try:
                # 2026-11-30: with a USB chooser / launcher ANR box in front, this attach hung 10+ min
                # with no error. A hard limit turns the hang into a retry (after closing pop-ups).
                device = _within(ATTACH_TIMEOUT, lambda: _attach(u2, serial), "uiautomator2 attach")
                return cls(device, guard)
            except Exception as exc:  # noqa: BLE001 - retried, then raised
                last = exc
                if attempt + 1 < attempts:
                    _close_popups_adb(serial)
                    time.sleep(3.0)
        raise RuntimeError(f"uiautomator2 did not attach to {serial}: {last}")

    def elements(self) -> list[Element]:
        self.guard.check("read the screen")
        import xml.etree.ElementTree as ET

        xml = ""
        for attempt in (0, 1):
            try:
                xml = _within(DUMP_TIMEOUT, self.device.dump_hierarchy, "screen read")
                break
            except ET.ParseError:
                return []
            except Exception:  # noqa: BLE001 - the server can drop between two reads; one retry is cheap
                if attempt:
                    raise
                time.sleep(2.0)
        try:
            root = ET.fromstring(xml)
        except ET.ParseError:
            return []
        out: list[Element] = []
        for node in root.iter("node"):
            bounds = (0, 0, 0, 0)
            m = re.match(r"\[(-?\d+),(-?\d+)\]\[(-?\d+),(-?\d+)\]", node.get("bounds", ""))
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
                )
            )
        return out

    def tap(self, element: Element) -> None:
        self.guard.check("tap the screen")
        if is_system_nav(element):
            # 2026-11-30: a "bottom-left tile" search picked the nav bar's Overview button and the
            # phone went to Recents mid-post. The robot uses press_back(), never the nav bar.
            import logging

            logging.getLogger("robotapp").warning("refused a tap on the system nav bar: %s", element.desc)
            return
        x, y = element.center
        x += random.randint(-8, 8)
        y += random.randint(-6, 6)
        self.device.click(x, y)
        jitter(350, 900)

    def long_press(self, element: Element) -> None:
        self.guard.check("long-press the screen")
        x, y = element.center
        self.device.long_click(x, y, 1.0)
        jitter(400, 900)

    def _editable(self, index: int = 0):
        """The text field to type into: the EditText at `index`, else whatever has focus.

        Aiming at the field element (rather than the focused window) is what works on Instagram:
        tapping its hint does not focus the EditText, and the form has two fields (username, password),
        so an un-indexed selector is ambiguous and uiautomator2 refuses it (real login, 2026-11-19).
        """
        try:
            field = self.device(className="android.widget.EditText", instance=index)
            if field.exists:
                return field
        except Exception:  # noqa: BLE001 - some builds have no such proxy
            pass
        return self.device(focused=True)

    def type_text(self, text: str, min_ms: int = 40, max_ms: int = 110, index: int = 0) -> None:
        """Put text in the field: the field's own setText first (works in any user, no IME needed)."""
        self.guard.check("type")
        field = self._editable(index)
        try:
            field.set_text(text)
            jitter(min_ms, max_ms)
            return
        except Exception:  # noqa: BLE001 - fall back to the IME
            pass
        for char in text:
            self.device.send_keys(char)
            jitter(min_ms, max_ms)

    def type_secret(self, secret: Secret, index: int = 1) -> None:
        """Human-speed, and the value is dropped by the caller right after (it is never logged).

        One character at a time through the field's own setText (appending): still through the
        uiautomator2 connection, never on a command line, and it does not need the IME (a fresh space
        has none, which is how the first real login submitted an empty form). `index` is the password
        field's position on screen.
        """
        value = secret.reveal()
        self.guard.check("type")
        field = self._editable(index)
        try:
            field.clear_text()
        except Exception:  # noqa: BLE001 - an empty field may refuse a clear
            pass
        typed = ""
        for char in value:
            typed += char
            try:
                field.set_text(typed)
            except Exception:  # noqa: BLE001 - fall back to the IME for this character
                self.device.send_keys(char)
            jitter(90, 260)
        del value

    def set_text(self, text: str) -> None:
        """Paste-like entry for a caption: one call, so newlines and emoji survive (a paste is what people do)."""
        self.guard.check("type")
        try:
            self.device(focused=True).set_text(text)
        except Exception:  # noqa: BLE001 - some fields refuse setText; the IME still works
            self.device.send_keys(text)
        jitter(300, 700)

    def clear_field(self) -> None:
        self.device(focused=True).clear_text()

    def press_back(self) -> None:
        self.device.press("back")
        jitter(250, 600)

    def hide_keyboard(self) -> None:
        """Close the IME so the screen's own buttons (a bottom "Next") can be tapped."""
        try:
            self.device.hide_keyboard()
        except Exception:  # noqa: BLE001 - Android refuses when no IME is up; not an error
            pass
        jitter(250, 600)

    def swipe_up(self) -> None:
        width, height = self.device.window_size()
        self.device.swipe(width // 2, int(height * 0.72), width // 2, int(height * 0.3), 0.25)
        jitter(900, 2600)

    def drag(self, x1: int, y1: int, x2: int, y2: int, steps: int = 20) -> None:
        """A controlled drag between two points: a wheel or a slider, where a full swipe is too coarse."""
        self.guard.check("type")
        self.device.swipe(x1, y1, x2, y2, steps / 10.0)
        jitter(400, 900)

    def screenshot(self, path: Path) -> None:
        self.guard.check("take a screenshot")
        path.parent.mkdir(parents=True, exist_ok=True)
        self.device.screenshot(str(path))

    def size(self) -> tuple[int, int]:
        width, height = self.device.window_size()
        return int(width), int(height)

    def clipboard(self) -> str | None:
        try:
            value = self.device.clipboard
            return str(value) if value else None
        except Exception:  # noqa: BLE001 - the IME may not expose the clipboard
            return None

    def focused_text(self) -> str | None:
        """What the text field holds: the focused window's text, else the EditText's own.

        On Instagram the keyboard window takes the focus, so `focused=True` reports nothing even when
        the field is full; the EditText's own text is the reliable answer.
        """
        try:
            info = self.device(focused=True).info
            text = str(info.get("text") or "").strip()
            if text:
                return text
        except Exception:  # noqa: BLE001 - no focused window at all
            pass
        try:
            field = self._editable(0)
            text = str(field.get_text() or "").strip()
            return text or None
        except Exception:  # noqa: BLE001
            return None


# Junk that pops over the screen the flow expects (2026-11-30: permission asks, Play's extra-files sheet,
# Instagram's templates sheet, "Not now" prompts). Labels are matched whole and case-free, and none of
# them is a post/share/upload/delete control, so clearing one can never publish or lose anything.
_ALLOW_FOR_USE = ("while using the app",)
_DECLINE = ("don't allow", "don’t allow", "deny")
_SAFE_DISMISS = ("not now", "skip", "maybe later", "later", "no thanks", "got it", "dismiss",
                 "dismiss update dialog", "not interested")
_NEVER = ("post", "share", "upload", "publish", "delete", "discard", "remove", "log out", "next")


def _label(e: Element) -> str:
    return ((e.text or "") + " " + (e.desc or "")).strip().lower().replace("’", "'")


def clear_blockers(screen: Screen, seen: list[Element], keep: tuple[str, ...] = ()) -> str | None:
    """Close one known pop-up that covers the expected screen. Returns what was done, or None.

    `keep`: words the expected screen itself shows; a control with one of them is never tapped.
    """
    labels = {_label(e): e for e in seen if (e.text or e.desc) and e.enabled}
    keep_l = tuple(k.lower() for k in keep)

    def ok(label: str) -> bool:
        return not any(k and k in label for k in keep_l) and not any(label == n for n in _NEVER)

    words = " ".join(labels)
    # Android's "<app> isn't responding" (ANR) box: Wait keeps every app as it is.
    if "isn't responding" in words or "isn’t responding" in words:
        if "wait" in labels:
            screen.tap(labels["wait"])
            time.sleep(2.0)
            return "app not responding: wait"
    # Android's own permission ask: camera/mic/media are needed to post; notifications are not.
    if "allow " in words and ("while using the app" in words or "don't allow" in words or "don’t allow" in words):
        if "notification" not in words:
            for want in _ALLOW_FOR_USE:
                if want in labels and ok(want):
                    screen.tap(labels[want])
                    time.sleep(1.2)
                    return f"permission: {want}"
        for want in ("don't allow",):
            if want in labels and ok(want):
                screen.tap(labels[want])
                time.sleep(1.2)
                return f"permission: {want}"
    # Play's "TikTok needs to download additional files" sheet and other 'download from play' asks.
    if "additional files" in words or "download from play" in words:
        for e in seen:
            lab = _label(e)
            if (lab in ("close", "dismiss", "dismiss update dialog", "not now")) and not e.resource_id.startswith("com.android.systemui:"):
                screen.tap(e)
                time.sleep(1.5)
                return f"play sheet: {lab}"
        screen.press_back()
        time.sleep(1.5)
        return "play sheet: back"
    # "Add to desktop" / "Add to home screen" shortcut asks (TikTok after Post, 2026-11-30): say no.
    if any(k in words for k in ("add to desktop", "add to home screen", "add to home", "home screen shortcut",
                                "add shortcut", "create shortcut")):
        for want in ("cancel", "not now", "no thanks", "no", "later", "close", "dismiss", "deny"):
            if want in labels and not labels[want].resource_id.startswith("com.android.systemui:"):
                screen.tap(labels[want])
                time.sleep(1.2)
                return f"shortcut ask: {want}"
        screen.press_back()
        time.sleep(1.2)
        return "shortcut ask: back"
    # A draft from an earlier run: "Keep editing your draft?" (Instagram), "Continue editing?" style asks.
    # A new post starts clean (2026-12-01, after dry runs left drafts in both spaces).
    if "keep editing" in words or "continue editing" in words or "edit draft" in words:
        for want in ("start new video", "start new", "discard", "start over", "new video"):
            if want in labels and ok(want):
                screen.tap(labels[want])
                time.sleep(1.5)
                return f"draft ask: {want}"
    # Android's "Use USB for" chooser (pops up when the cable wiggles, 2026-11-30): back closes it.
    if "use usb for" in words or "usb preferences" in words or "file transfer" in words and "ptp" in words:
        screen.press_back()
        time.sleep(1.5)
        return "usb chooser: back"
    # Instagram's templates browser (no way forward from it).
    if ("browse" in labels and "saved" in labels) or "recommended for you" in labels:
        screen.press_back()
        time.sleep(1.5)
        return "templates sheet: back"
    for want in _SAFE_DISMISS:
        if want in labels and ok(want) and not labels[want].resource_id.startswith("com.android.systemui:"):
            screen.tap(labels[want])
            time.sleep(1.2)
            return f"dismissed: {want}"
    return None


def wait_for(screen: Screen, signature: Signature, timeout_s: float = 45.0, poll_s: float = 1.0,
             clear: bool = True) -> list[Element]:
    """Poll the screen until the signature matches. Raises ScreenTimeout with the texts it did see.

    After two misses in a row it clears one known pop-up (clear_blockers) before looking again.
    """
    deadline = time.monotonic() + timeout_s
    seen: list[Element] = []
    misses = 0
    keep = tuple(getattr(signature, "any_of", ()) or ()) + tuple(getattr(signature, "all_of", ()) or ())
    while time.monotonic() < deadline:
        seen = screen.elements()
        if signature.matches(seen):
            return seen
        misses += 1
        if clear and misses >= 2:
            try:
                done = clear_blockers(screen, seen, keep)
            except Exception:  # noqa: BLE001 - clearing is best effort, never the reason a wait fails
                done = None
            if done:
                import logging

                logging.getLogger(__name__).info("cleared a pop-up while waiting for %s: %s", signature.name, done)
                misses = 0
                continue
        time.sleep(poll_s)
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

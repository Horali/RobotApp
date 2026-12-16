"""Production Android touch input driver over `/dev/uhid` (with `TouchInject` fallback).

Replaces synthetic `uiautomator2` JSON-RPC clicks/swipes (`deviceId=0`, constant `pressure=1.0`,
`size=0.0`, `historySize=0`) and `adb shell input` (`deviceId=-1`) with real kernel-delivered
touch events synthesized by `robotapp.touch_model.TouchSynthesizer`.

On Infinix X6815D (Android 13, API 33, kernel 4.19.191+):
- Primary backend (`uhid` with default `--mode uinput`): `/data/local/tmp/uhid_touch_arm64` opens
  `/dev/uinput` (labeled `u:object_r:uhid_device:s0` on Infinix, accessible to UID 2000 `shell`
  with GID `3011 uhid`) and registers an internal Protocol B MultiTouch touchscreen (`INPUT_PROP_DIRECT`,
  `name="mtk-tpd"`, `bus=0x0000`, `MultiTouchInputMapper`), delivering positive `deviceId > 0`,
  `isVirtual() == false`, `isExternal() == false`, `TOOL_TYPE_FINGER`, `flags == 0`, valid
  `verifyInputEvent()`, dynamic `pressure`, dynamic `size`, separate elliptical `touchMajor`/`touchMinor`,
  sub-pixel float coordinates, and native Android VSYNC batching (`getHistorySize() > 0`).
  Alternative `/dev/uhid` modes (`--mode toolwidth` and `--mode default`) remain supported for
  non-uinput kernels.
- Fallback backend (`inject`): `app_process / TouchInject` (`touch_tools.dex`) sharing the exact
  same stdin/stdout wire protocol when kernel input devices are unavailable on another device.
"""

from __future__ import annotations

import atexit
import logging
import subprocess
import threading
import weakref
from pathlib import Path
from typing import Callable, Iterable

from .config import REPO_ROOT, Settings
from .touch_model import INFINIX_HEIGHT, INFINIX_WIDTH, TouchSample, TouchStroke, TouchSynthesizer
from .window import WindowGuard

log = logging.getLogger("robotapp")

TOOLS_DIR = REPO_ROOT / "tools" / "uhid_touch"
LOCAL_UHID_BIN = TOOLS_DIR / "uhid_touch_arm64"
LOCAL_INJECT_DEX = TOOLS_DIR / "touch_tools.dex"
REMOTE_UHID_BIN = "/data/local/tmp/uhid_touch_arm64"
REMOTE_INJECT_DEX = "/data/local/tmp/touch_tools.dex"

# Default verified Infinix X6815D virtual touchscreen settings (may be overridden via kwargs/env).
DEFAULT_UHID_MODE = "uinput"
DEFAULT_UHID_NAME = "mtk-tpd"
DEFAULT_UHID_VENDOR = 0
DEFAULT_UHID_PRODUCT = 0

_LIVE_DRIVERS: "weakref.WeakSet[InputDriver]" = weakref.WeakSet()


def _cleanup_all_drivers() -> None:
    for drv in list(_LIVE_DRIVERS):
        try:
            drv.close()
        except Exception:  # noqa: BLE001
            pass


atexit.register(_cleanup_all_drivers)


def format_stroke_commands(stroke: TouchStroke, *, include_geometry: bool = False) -> list[str]:
    """Serialize a `TouchStroke` into wire protocol lines (`STROKE <n>` + sample rows).

    `uhid_touch` and `TouchInject` accumulate relative `dt_ms` from sample 0 (`dt_ms=0`) onward.
    If the final sample duplicates the preceding contact (typical Android `ACTION_UP`), emit a
    terminal release line with `p=0.0` at the final `dt_ms` so the C/Java daemon lifts the touch
    at the exact human contact release timestamp.
    """
    samples = stroke.samples
    if not samples:
        return []
    n = len(samples)
    lines = [f"STROKE {n}"]
    prev_t = samples[0].t_ms
    for idx, s in enumerate(samples):
        dt = 0.0 if idx == 0 else max(0.0, float(s.t_ms - prev_t))
        prev_t = s.t_ms
        # Final sample is ACTION_UP lift -> pressure 0.0 signals release at this exact timestamp
        is_release = idx == n - 1 and n >= 2
        p_val = 0.0 if is_release else max(0.01, min(1.0, float(s.pressure)))
        s_val = 0.0 if is_release else max(0.0, min(1.0, float(s.size)))
        if include_geometry:
            tmaj = 0.0 if is_release else max(0.0, float(s.touch_major))
            tmin = 0.0 if is_release else max(0.0, float(s.touch_minor))
            lines.append(f"{dt:.2f} {s.x:.2f} {s.y:.2f} {p_val:.6f} {s_val:.6f} {tmaj:.2f} {tmin:.2f}")
        else:
            lines.append(f"{dt:.2f} {s.x:.2f} {s.y:.2f} {p_val:.6f} {s_val:.6f}")
    return lines


class InputDriver:
    """Managed persistent touch daemon client over ADB stdin/stdout."""

    def __init__(
        self,
        adb: Path,
        serial: str,
        *,
        guard: WindowGuard | None = None,
        synthesizer: TouchSynthesizer | None = None,
        backend: str = "uhid",
        uhid_mode: str = DEFAULT_UHID_MODE,
        uhid_name: str = DEFAULT_UHID_NAME,
        uhid_vendor: int = DEFAULT_UHID_VENDOR,
        uhid_product: int = DEFAULT_UHID_PRODUCT,
        width: int = INFINIX_WIDTH,
        height: int = INFINIX_HEIGHT,
        scale: int | None = None,
        popen_factory: Callable[..., subprocess.Popen] | None = None,
        runner: Callable[..., subprocess.CompletedProcess] | None = None,
        phone=None,
    ) -> None:
        self.adb = Path(adb)
        self.serial = serial
        self.phone = phone
        self.guard = guard or WindowGuard()
        self.synth = synthesizer or TouchSynthesizer(
            hardware_profile="infinix_mtk" if uhid_mode == "uinput" else "generic"
        )
        self.backend = backend
        self.uhid_mode = uhid_mode
        self.uhid_name = uhid_name
        self.uhid_vendor = uhid_vendor
        self.uhid_product = uhid_product
        self.width = width
        self.height = height
        self.scale = scale if scale is not None else (1 if uhid_mode == "uinput" else 10)
        self._popen = popen_factory or subprocess.Popen
        self._run = runner or subprocess.run
        self._proc: subprocess.Popen | None = None
        self._active_backend: str | None = None
        self._pushed_backends: set[str] = set()
        self._lock = threading.Lock()
        _LIVE_DRIVERS.add(self)

    @classmethod
    def for_serial(
        cls,
        serial: str,
        *,
        guard: WindowGuard | None = None,
        adb: Path | None = None,
        backend: str = "uhid",
        phone=None,
    ) -> "InputDriver | None":
        """Create an `InputDriver` if local binaries exist and ADB path is configured."""
        if not serial or serial.startswith("fake"):
            return None
        if not LOCAL_UHID_BIN.exists() and not LOCAL_INJECT_DEX.exists():
            return None
        adb_path = Path(adb) if adb is not None else Settings.load().adb
        chosen = backend if (backend == "uhid" and LOCAL_UHID_BIN.exists()) else "inject"
        if chosen == "inject" and not LOCAL_INJECT_DEX.exists():
            return None
        return cls(adb_path, serial, guard=guard, backend=chosen, phone=phone)

    # -- lifecycle ---------------------------------------------------------------------------------
    def _ensure_pushed(self, which: str) -> None:
        if which in self._pushed_backends:
            return
        if which == "uhid":
            if not LOCAL_UHID_BIN.exists():
                raise FileNotFoundError(f"missing UHID binary: {LOCAL_UHID_BIN}")
            self._run(
                [str(self.adb), "-s", self.serial, "push", str(LOCAL_UHID_BIN), REMOTE_UHID_BIN],
                capture_output=True,
                timeout=30,
                check=True,
            )
            self._run(
                [str(self.adb), "-s", self.serial, "shell", f"chmod 755 {REMOTE_UHID_BIN}"],
                capture_output=True,
                timeout=15,
                check=True,
            )
        else:
            if not LOCAL_INJECT_DEX.exists():
                raise FileNotFoundError(f"missing TouchInject dex: {LOCAL_INJECT_DEX}")
            self._run(
                [str(self.adb), "-s", self.serial, "push", str(LOCAL_INJECT_DEX), REMOTE_INJECT_DEX],
                capture_output=True,
                timeout=30,
                check=True,
            )
        self._pushed_backends.add(which)

    def _build_remote_cmd(self, which: str) -> list[str]:
        if which == "uhid":
            shell_cmd = (
                f"{REMOTE_UHID_BIN} --mode {self.uhid_mode} --name {self.uhid_name} "
                f"--width {self.width} --height {self.height} --scale {self.scale}"
            )
            if self.uhid_vendor:
                shell_cmd += f" --vendor 0x{self.uhid_vendor:04x}"
            if self.uhid_product:
                shell_cmd += f" --product 0x{self.uhid_product:04x}"
            return [str(self.adb), "-s", self.serial, "shell", shell_cmd]
        return [
            str(self.adb),
            "-s",
            self.serial,
            "shell",
            f"CLASSPATH={REMOTE_INJECT_DEX} app_process / TouchInject --display 0 --size-px 100",
        ]

    def _start_backend(self, which: str) -> None:
        self._ensure_pushed(which)
        cmd = self._build_remote_cmd(which)
        proc = self._popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            bufsize=1,
        )
        self._proc = proc
        self._active_backend = which
        try:
            reply = self._send_raw_locked(["PING"], timeout_s=8.0)
            if not reply.startswith("PONG"):
                raise RuntimeError(f"unexpected {which} PING reply: {reply!r}")
            log.info("input_driver: %s backend ready (%s)", which, reply)
        except Exception:
            self._stop_locked()
            raise

    def _sync_serial_locked(self) -> None:
        live = str(getattr(self.phone, "serial", "") or "")
        if live and live != self.serial:
            self._stop_locked()
            self.serial = live

    def start(self) -> str:
        """Start the persistent daemon (primary `uhid`, falling back to `inject` if needed)."""
        self.guard.check("start input driver")
        with self._lock:
            self._sync_serial_locked()
            if self._proc is not None and self._proc.poll() is None:
                return self._active_backend or self.backend
            order = [self.backend] + (["inject"] if self.backend == "uhid" and LOCAL_INJECT_DEX.exists() else [])
            last_exc: Exception | None = None
            for cand in order:
                try:
                    self._start_backend(cand)
                    return cand
                except Exception as exc:  # noqa: BLE001 - try fallback backend
                    log.warning("input_driver: %s backend failed to start: %s", cand, exc)
                    last_exc = exc
            raise RuntimeError(f"could not start any input driver backend: {last_exc}")

    def _send_raw_locked(self, lines: Iterable[str], *, timeout_s: float = 15.0) -> str:
        proc = self._proc
        if proc is None or proc.poll() is not None or proc.stdin is None or proc.stdout is None:
            raise RuntimeError("input driver daemon is not running")
        payload = "\n".join(lines) + "\n"
        dispatched = False
        try:
            # Mark dispatched BEFORE writing: with `bufsize=1`, `write()` flushes lines to the
            # daemon mid-call, so any broken pipe during write/flush may already have delivered
            # touch bytes and must never trigger a retry or u2 fallback.
            dispatched = True
            proc.stdin.write(payload)
            proc.stdin.flush()

            box: dict[str, object] = {}

            def _read_line() -> None:
                try:
                    box["line"] = proc.stdout.readline()
                except BaseException as exc:  # noqa: BLE001
                    box["err"] = exc

            reader = threading.Thread(target=_read_line, daemon=True)
            reader.start()
            reader.join(timeout_s)
            if reader.is_alive():
                raise TimeoutError(f"input driver reply timed out after {timeout_s:.1f}s")
            if "err" in box:
                raise box["err"]  # type: ignore[misc]
            line = str(box.get("line") or "").strip()
            if not line:
                raise RuntimeError("input driver closed stdout unexpectedly")
            return line
        except Exception as exc:  # noqa: BLE001
            if dispatched:
                try:
                    setattr(exc, "_stroke_dispatched", True)
                except Exception:  # noqa: BLE001
                    pass
            raise
        return line

    def _stop_locked(self) -> None:
        proc = self._proc
        self._proc = None
        self._active_backend = None
        if proc is None:
            return
        try:
            if proc.poll() is None and proc.stdin is not None:
                proc.stdin.write("QUIT\n")
                proc.stdin.flush()
                proc.stdin.close()
        except Exception:  # noqa: BLE001
            pass
        try:
            proc.wait(timeout=3.0)
        except Exception:  # noqa: BLE001
            try:
                proc.terminate()
                proc.wait(timeout=2.0)
            except Exception:  # noqa: BLE001
                try:
                    proc.kill()
                except Exception:  # noqa: BLE001
                    pass

    def close(self) -> None:
        """Cleanly destroy the virtual UHID touchscreen and terminate the daemon."""
        with self._lock:
            self._stop_locked()

    def __enter__(self) -> "InputDriver":
        self.start()
        return self

    def __exit__(self, *exc) -> bool:
        self.close()
        return False

    # -- touch execution ---------------------------------------------------------------------------
    def execute_stroke(self, stroke: TouchStroke) -> None:
        """Send a synthesized `TouchStroke` to the live phone daemon and wait for completion."""
        self.guard.check("send touch stroke")
        if not stroke.samples:
            return
        for attempt in (0, 1):
            try:
                self.start()
            except Exception:
                if attempt:
                    raise
                relink = getattr(self.phone, "_relink", None)
                if callable(relink) and relink():
                    continue
                raise
            with self._lock:
                include_geom = self._active_backend == "inject"
                lines = format_stroke_commands(stroke, include_geometry=include_geom)
                est_s = max(5.0, (stroke.samples[-1].t_ms / 1000.0) + 5.0)
                try:
                    reply = self._send_raw_locked(lines, timeout_s=est_s)
                    if reply != "OK":
                        err = RuntimeError(f"input driver rejected stroke: {reply!r}")
                        setattr(err, "_stroke_dispatched", True)
                        raise err
                    return
                except Exception as exc:
                    self._stop_locked()
                    if attempt or getattr(exc, "_stroke_dispatched", False):
                        raise
            relink = getattr(self.phone, "_relink", None)
            if callable(relink):
                try:
                    relink()
                except Exception:  # noqa: BLE001
                    pass

    def tap(
        self,
        x: float,
        y: float,
        *,
        width: int | None = None,
        height: int | None = None,
        duration_ms: float | None = None,
    ) -> TouchStroke:
        """Execute a human tap with micro-drift and viscoelastic pressure/size pulse.

        When `duration_ms` is given (for example short 40-75 ms stock-keyboard key taps),
        scales the tap stroke hold duration to that exact millisecond target while leaving
        normal (`duration_ms=None`) tap timing untouched.
        """
        stroke = self.synth.tap(
            x,
            y,
            width=width or self.width,
            height=height or self.height,
            duration_ms=duration_ms,
        )
        self.execute_stroke(stroke)
        return stroke

    def long_press(
        self,
        x: float,
        y: float,
        *,
        width: int | None = None,
        height: int | None = None,
        duration_ms: float = 650.0,
    ) -> TouchStroke:
        """Execute a human long press with 8-12 Hz physiological tremor."""
        stroke = self.synth.long_press(
            x,
            y,
            width=width or self.width,
            height=height or self.height,
            duration_ms=duration_ms,
        )
        self.execute_stroke(stroke)
        return stroke

    def swipe(
        self,
        start: tuple[float, float],
        end: tuple[float, float],
        *,
        width: int | None = None,
        height: int | None = None,
        duration_s: float | None = None,
        kind: str = "swipe",
    ) -> TouchStroke:
        """Execute a targeted human swipe between `start` and `end`."""
        stroke = self.synth.swipe(
            start,
            end,
            width=width or self.width,
            height=height or self.height,
            duration_s=duration_s,
            kind=kind,
        )
        self.execute_stroke(stroke)
        return stroke

    def feed_swipe(
        self,
        width: int | None = None,
        height: int | None = None,
        *,
        direction: str = "up",
    ) -> TouchStroke:
        """Execute a natural human vertical or horizontal feed swipe."""
        stroke = self.synth.feed_swipe(
            width=width or self.width,
            height=height or self.height,
            direction=direction,
        )
        self.execute_stroke(stroke)
        return stroke

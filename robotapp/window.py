"""The 06:00-10:00 WIB rule and the shared phone lock (PLAN §7.2, §9).

The user's firm rule: the robot touches the phone only between 06:00 and 10:00 Asia/Jakarta. Outside that the
phone belongs to their other scripts, so the robot sends no commands at all — not even a read. Everything that
talks to the phone goes through `Phone`, and `Phone` asks `WindowGuard` first, so the rule cannot be forgotten
in one code path.

The lock is a small file on the laptop (`%LOCALAPPDATA%\\PhoneLock\\phone.lock`) shared with those other
scripts: whoever holds it may drive the phone. The robot takes it at 06:00 and gives it back by 10:00. A lock
whose `until` has passed, or whose holder is gone, is stale and may be taken over.
"""

from __future__ import annotations

import json
import os
import time
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime, time as dtime, timedelta, timezone as dt_timezone
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

try:
    WIB = ZoneInfo("Asia/Jakarta")
except ZoneInfoNotFoundError:  # Windows has no tz database: `pip install tzdata` fixes it, this keeps it running
    WIB = dt_timezone(timedelta(hours=7), "WIB")  # Indonesia has no daylight saving
WINDOW_START = dtime(6, 0)
WINDOW_END = dtime(10, 0)
NO_POST_AFTER = dtime(9, 55)

WARMUP_START = dtime(0, 0)
WARMUP_END = dtime(5, 0)
NO_WARMUP_START_AFTER = dtime(4, 45)
WARMUP_HARD_STOP = dtime(4, 55)

ACCOUNT_START = dtime(10, 0)
ACCOUNT_END = dtime(23, 30)

# Slot swap window: allowed at any hour EXCEPT 05:30-10:00 WIB (morning posts + prep).
SWAP_BLOCKED_START = dtime(5, 30)
SWAP_BLOCKED_END = dtime(10, 0)

# All-day mode (owner's order, 2026-12-24): while no brand posts, warmup, account work and slot jobs may use the phone
# at any hour. The switch is the file `data/phone_all_day.json` with {"on": true}; ClipMaker reads the same file.
# Posting never reads it: `in_window`, `post_allowed` and `check_post` keep their own hours. A session still ends
# before midnight WIB, because the warmup days and caps are counted per WIB date.
ALL_DAY_LAST_START = dtime(23, 45)
ALL_DAY_HARD_STOP = dtime(23, 55)


def all_day_path() -> Path:
    return default_fallback_lock_path().parent / "phone_all_day.json"


def all_day() -> bool:
    """True when the owner opened the phone for warmup, account and slot work at any hour."""
    try:
        return json.loads(all_day_path().read_text(encoding="utf-8")).get("on") is True
    except (OSError, ValueError, AttributeError):
        return False


# Build mode: while the robot is being built there is no other script on the phone, so the user allowed it to be
# used at any hour (2026-11-18). Off unless this variable is set, and every use is logged loudly.
BUILD_MODE_ENV = "ROBOTAPP_BUILD_MODE"
_build_warned = False


def build_mode() -> bool:
    return os.environ.get(BUILD_MODE_ENV, "").strip().lower() in ("1", "true", "yes", "on")


# Prep mode (2026-12-11): ClipMaker's pre-flight watchdog (`tools/robot_watch.py`) checks and repairs the phone
# (doctor, connect, Wi-Fi sync, VPN) from 30 min before the post window until 5 min after it. Until now it used
# BUILD MODE, which also allows a Post press at any hour. Prep mode allows only non-post phone commands, and only
# in that band; `check_post` never honors it.
PREP_MODE_ENV = "ROBOTAPP_PREP_MODE"
PREP_LEAD = timedelta(minutes=30)
PREP_TAIL = timedelta(minutes=5)


def prep_mode(moment: datetime | None = None) -> bool:
    """True when ROBOTAPP_PREP_MODE=1 and ``moment`` is in the prep band around today's post window."""
    if os.environ.get(PREP_MODE_ENV, "").strip().lower() not in ("1", "true", "yes", "on"):
        return False
    moment = moment or now_wib()
    start, end = window_bounds(moment.astimezone(WIB).date())
    return start - PREP_LEAD <= moment < end + PREP_TAIL


def _warn_build_mode(action: str, moment: datetime, window_label: str = "06:00-10:00", desc: str | None = None) -> None:
    """Once per process: using the phone outside the window must never be silent."""
    global _build_warned
    if _build_warned:
        return
    _build_warned = True
    import logging

    logging.getLogger("robotapp").warning(
        "BUILD MODE (%s=1): %s at %s, outside the %s window (%s). "
        "Unset it before any other script shares this phone.",
        BUILD_MODE_ENV,
        action,
        moment.strftime("%H:%M"),
        window_label,
        desc or describe(moment),
    )


class OutsideWindow(RuntimeError):
    """Raised instead of touching the phone outside the allowed WIB window."""


class LockHeld(RuntimeError):
    """Raised when another program (or another robot job) holds the phone lock."""


def now_wib() -> datetime:
    return datetime.now(WIB)


# One-day window override (owner's order, 2026-12-11): a dated JSON file next to the shared phone lock moves the
# post window for that one WIB date only, e.g. {"date": "2026-12-11", "start": "10:45", "end": "13:45"}.
# ClipMaker reads the same file. Any other date, a bad file or no file keeps 06:00-10:00 (never a standing switch).
# Every other hard stop (publish latch, journal claims, battery/heat, CAPTCHA pause) is unchanged.
_override_warned: set[str] = set()


def window_override_path() -> Path:
    return default_lock_path().parent / "window_override.json"


def window_override(day: date) -> tuple[datetime, datetime] | None:
    """The override window for ``day`` when the dated file names that day, else None."""
    try:
        body = json.loads(window_override_path().read_text(encoding="utf-8"))
        if str(body.get("date")) != day.isoformat():
            return None
        sh, sm = (int(x) for x in str(body["start"]).split(":"))
        eh, em = (int(x) for x in str(body["end"]).split(":"))
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None
    start = datetime.combine(day, dtime(sh, sm), WIB)
    end = datetime.combine(day, dtime(eh, em), WIB)
    if not start < end:
        return None
    key = day.isoformat()
    if key not in _override_warned:
        _override_warned.add(key)
        import logging

        logging.getLogger("robotapp").warning(
            "WINDOW OVERRIDE for %s: posting window is %s-%s WIB today only (owner's order, %s).",
            key, f"{start:%H:%M}", f"{end:%H:%M}", window_override_path(),
        )
    return start, end


def window_bounds(day: date | None = None) -> tuple[datetime, datetime]:
    """Today's window as two aware datetimes (start included, end excluded)."""
    day = day or now_wib().date()
    ov = window_override(day)
    if ov is not None:
        return ov
    return (
        datetime.combine(day, WINDOW_START, WIB),
        datetime.combine(day, WINDOW_END, WIB),
    )


def no_post_after(day: date | None = None) -> datetime:
    """The last moment a Post may be pressed on ``day``: 09:55, or 5 min before an override's end."""
    day = day or now_wib().date()
    ov = window_override(day)
    if ov is not None:
        return ov[1] - timedelta(minutes=5)
    return datetime.combine(day, NO_POST_AFTER, WIB)


def in_window(moment: datetime | None = None) -> bool:
    moment = moment or now_wib()
    start, end = window_bounds(moment.date())
    return start <= moment < end


def post_allowed(moment: datetime | None = None) -> bool:
    """A Post/Share/Upload is never pressed after 09:55 (§7.2), nor outside the window."""
    moment = moment or now_wib()
    start, _ = window_bounds(moment.date())
    return start <= moment < no_post_after(moment.date())


def seconds_left(moment: datetime | None = None) -> float:
    moment = moment or now_wib()
    _, end = window_bounds(moment.date())
    return max(0.0, (end - moment).total_seconds())


def describe(moment: datetime | None = None) -> str:
    moment = moment or now_wib()
    if in_window(moment):
        return f"inside the window, {seconds_left(moment) / 60:.0f} min left"
    start, end = window_bounds(moment.date())
    if moment < start:
        return f"before the window (opens {start:%H:%M} WIB, in {(start - moment).total_seconds() / 60:.0f} min)"
    return f"after the window (closed {end:%H:%M} WIB)"


def warmup_window_bounds(day: date | None = None) -> tuple[datetime, datetime]:
    """Today's warmup window (00:00-05:00 WIB) as two aware datetimes."""
    day = day or now_wib().date()
    start = datetime.combine(day, WARMUP_START, WIB)
    return start, start + timedelta(days=1) if all_day() else datetime.combine(day, WARMUP_END, WIB)


def in_warmup_window(moment: datetime | None = None) -> bool:
    moment = moment or now_wib()
    start, end = warmup_window_bounds(moment.date())
    return start <= moment < end


def warmup_start_allowed(moment: datetime | None = None) -> bool:
    """New warmup sessions only start during 00:00-04:45 WIB so the phone cools before 06:00."""
    moment = moment or now_wib()
    start, _ = warmup_window_bounds(moment.date())
    last = ALL_DAY_LAST_START if all_day() else NO_WARMUP_START_AFTER
    return start <= moment < datetime.combine(moment.date(), last, WIB)


def warmup_hard_stop(day: date) -> datetime:
    """The moment a running warmup session must end on ``day``."""
    return datetime.combine(day, ALL_DAY_HARD_STOP if all_day() else WARMUP_HARD_STOP, WIB)


def warmup_active_allowed(moment: datetime | None = None) -> bool:
    """Running warmup sessions hard-stop at 04:55 WIB to cool before 06:00."""
    moment = moment or now_wib()
    start, _ = warmup_window_bounds(moment.date())
    return start <= moment < warmup_hard_stop(moment.date())


def warmup_seconds_left(moment: datetime | None = None) -> float:
    """Seconds until the 04:55 WIB hard stop, or 0.0 outside the active warmup window."""
    moment = moment or now_wib()
    if not warmup_active_allowed(moment):
        return 0.0
    cutoff = warmup_hard_stop(moment.date())
    return max(0.0, (cutoff - moment).total_seconds())


def describe_warmup(moment: datetime | None = None) -> str:
    moment = moment or now_wib()
    if in_warmup_window(moment):
        _, end = warmup_window_bounds(moment.date())
        return f"inside the warmup window, {(end - moment).total_seconds() / 60:.0f} min left"
    next_open = datetime.combine(moment.date() + timedelta(days=1), WARMUP_START, WIB)
    return f"outside the 00:00-05:00 warmup window (opens {next_open:%H:%M} WIB, in {(next_open - moment).total_seconds() / 60:.0f} min)"


def account_window_bounds(day: date | None = None) -> tuple[datetime, datetime]:
    """Today's account-management window (10:00-23:30 WIB) as two aware datetimes."""
    day = day or now_wib().date()
    if all_day():
        start = datetime.combine(day, dtime(0, 0), WIB)
        return start, start + timedelta(days=1)
    return (
        datetime.combine(day, ACCOUNT_START, WIB),
        datetime.combine(day, ACCOUNT_END, WIB),
    )


def in_account_window(moment: datetime | None = None) -> bool:
    moment = moment or now_wib()
    start, end = account_window_bounds(moment.date())
    return start <= moment < end


def describe_account(moment: datetime | None = None) -> str:
    moment = moment or now_wib()
    start, end = account_window_bounds(moment.date())
    if in_account_window(moment):
        return f"inside the account window, {(end - moment).total_seconds() / 60:.0f} min left"
    next_open = start if moment < start else datetime.combine(moment.date() + timedelta(days=1), ACCOUNT_START, WIB)
    return (
        f"outside the 10:00-23:30 account window "
        f"(opens {next_open:%H:%M} WIB, in {(next_open - moment).total_seconds() / 60:.0f} min)"
    )


def swap_window_allowed(moment: datetime | None = None) -> bool:
    """Slot swaps may run only outside 05:30-10:00 WIB (never during morning posts/prep)."""
    if all_day():
        return True
    t = (moment or now_wib()).astimezone(WIB).time()
    return not (SWAP_BLOCKED_START <= t < SWAP_BLOCKED_END)


def describe_swap(moment: datetime | None = None) -> str:
    moment = (moment or now_wib()).astimezone(WIB)
    if all_day():
        return "slot swap allowed (all-day mode)"
    if swap_window_allowed(moment):
        next_block = datetime.combine(moment.date(), SWAP_BLOCKED_START, WIB)
        if moment >= next_block:
            next_block = datetime.combine(moment.date() + timedelta(days=1), SWAP_BLOCKED_START, WIB)
        return f"slot swap allowed ({(next_block - moment).total_seconds() / 60:.0f} min until 05:30 WIB block)"
    reopen = datetime.combine(moment.date(), SWAP_BLOCKED_END, WIB)
    return f"blocked during 05:30-10:00 WIB morning window (reopens 10:00 WIB, in {(reopen - moment).total_seconds() / 60:.0f} min)"


class WindowGuard:
    """The gate every phone command passes. `clock` is injectable so tests can move time.

    `mode`: ``"post"`` (06:00-10:00 WIB), ``"warmup"`` (00:00-05:00 WIB, never allows posting),
    ``"account"`` (10:00-23:30 WIB, never allows posting), or ``"swap"`` (outside 05:30-10:00 WIB,
    never allows posting and never bypassed by build mode).
    `allow_outside` overrides the window for a test; the build-mode switch is the environment variable, so a
    normal run can never be outside the window by accident.
    """

    def __init__(self, clock=now_wib, allow_outside: bool | None = None, mode: str = "post") -> None:
        if mode not in ("post", "warmup", "account", "swap"):
            raise ValueError(f"unknown WindowGuard mode {mode!r}")
        self._clock = clock
        self._allow_outside = allow_outside
        self.mode = mode
        self._cleanup_depth = 0

    def _outside_ok(self) -> bool:
        return self._allow_outside if self._allow_outside is not None else build_mode()

    @contextmanager
    def cleanup(self):
        """Allow safe teardown (leave_space, restore Jakarta TZ, stayon=0) even past window end.

        Never relaxes `check_post()`: posting stays strictly blocked outside the post window and
        in non-post modes.
        """
        self._cleanup_depth += 1
        try:
            yield
        finally:
            self._cleanup_depth -= 1

    def check(self, action: str = "touch the phone") -> None:
        if self._cleanup_depth > 0:
            return
        moment = self._clock()
        if self.mode == "warmup":
            if in_warmup_window(moment):
                return
            if self._outside_ok():
                _warn_build_mode(action, moment, "00:00-05:00", describe_warmup(moment))
                return
            raise OutsideWindow(
                f"refusing to {action}: it is {moment:%H:%M} WIB, outside the 00:00-05:00 warmup window "
                f"({describe_warmup(moment)})."
            )
        if self.mode == "account":
            if in_account_window(moment):
                return
            if self._outside_ok():
                _warn_build_mode(action, moment, "10:00-23:30", describe_account(moment))
                return
            raise OutsideWindow(
                f"refusing to {action}: it is {moment:%H:%M} WIB, outside the 10:00-23:30 account window "
                f"({describe_account(moment)})."
            )
        if self.mode == "swap":
            if swap_window_allowed(moment):
                return
            if self._allow_outside:
                return
            raise OutsideWindow(
                f"refusing to {action}: it is {moment:%H:%M} WIB, inside the 05:30-10:00 WIB block "
                f"({describe_swap(moment)})."
            )
        if in_window(moment):
            return
        if self._allow_outside is None and prep_mode(moment):
            return  # pre-flight checks and repairs only: check_post() never honors prep mode
        if self._outside_ok():
            _warn_build_mode(action, moment)
            return
        raise OutsideWindow(
            f"refusing to {action}: it is {moment:%H:%M} WIB, outside the 06:00-10:00 window "
            f"({describe(moment)}). The phone belongs to the other scripts until 06:00."
        )

    def check_post(self, action: str = "press Post") -> None:
        if self.mode in ("warmup", "account", "swap"):
            raise OutsideWindow(f"refusing to {action}: {self.mode} mode never presses Post/Share/Upload.")
        moment = self._clock()
        if post_allowed(moment):
            return
        if self._outside_ok():
            _warn_build_mode(action, moment)
            return
        raise OutsideWindow(
            f"refusing to {action} at {moment:%H:%M} WIB: no post after 09:55, and none outside 06:00-10:00."
        )


def default_lock_path() -> Path:
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(base) / "PhoneLock" / "phone.lock"


def low_integrity_lock_path() -> Path:
    """The shared lock for a Low-integrity Python (2026-12-11).

    The Codex sandbox gives the project folders a Low mandatory label, so the venv's python.exe runs at Low
    integrity: it may read %LOCALAPPDATA% but not write there. AppData\\LocalLow is the folder Windows keeps
    writable for Low processes, and every lock reader also checks it.
    """
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(base).parent / "LocalLow" / "PhoneLock" / "phone.lock"


def default_fallback_lock_path() -> Path:
    env_data = os.environ.get("ROBOTAPP_DATA", "").strip()
    if env_data:
        return Path(env_data) / "phone.lock"
    return Path(__file__).resolve().parent.parent / "data" / "phone.lock"


@dataclass
class LockInfo:
    holder: str
    pid: int
    since: str
    until: str

    def to_json(self) -> str:
        return json.dumps(self.__dict__, ensure_ascii=False)


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        # os.kill(pid, 0) would TERMINATE the process on Windows, so ask the kernel instead.
        import ctypes
        from ctypes import wintypes

        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        ERROR_ACCESS_DENIED = 5
        STILL_ACTIVE = 259
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        open_process = kernel32.OpenProcess
        open_process.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        open_process.restype = wintypes.HANDLE
        handle = open_process(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            # Low-integrity .venv Python receives ERROR_ACCESS_DENIED when checking a live
            # Medium-integrity process; never treat access-denied as a dead holder (prevents lock theft).
            return ctypes.get_last_error() == ERROR_ACCESS_DENIED
        get_exit_code = kernel32.GetExitCodeProcess
        get_exit_code.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
        get_exit_code.restype = wintypes.BOOL
        close_handle = kernel32.CloseHandle
        close_handle.argtypes = (wintypes.HANDLE,)
        close_handle.restype = wintypes.BOOL
        try:
            code = wintypes.DWORD()
            if not get_exit_code(handle, ctypes.byref(code)):
                # Fail safe: treat an unreadable exit status on a live handle as alive (never steal lock).
                return True
            return code.value == STILL_ACTIVE
        finally:
            close_handle(handle)
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


class PhoneLock:
    """The laptop-wide lock file. `holder` is what other scripts see; `until` is when it goes stale."""

    def __init__(
        self,
        holder: str = "robotapp",
        path: Path | None = None,
        fallback: Path | None = None,
        *,
        pid: int | None = None,
    ) -> None:
        self.holder = holder
        self._primary = path or default_lock_path()
        self._fallback = default_fallback_lock_path() if (path is None and fallback is None) else fallback
        self._low = low_integrity_lock_path() if path is None else None
        self.path = self._primary
        self.pid = os.getpid() if pid is None else int(pid)

    def _candidate_paths(self) -> list[Path]:
        paths = [self._primary]
        for extra in (self._low, self._fallback):
            if extra is not None and extra not in paths:
                paths.append(extra)
        return paths

    @staticmethod
    def _read_at(target: Path) -> LockInfo | None:
        try:
            raw = json.loads(target.read_text(encoding="utf-8"))
            return LockInfo(str(raw["holder"]), int(raw["pid"]), str(raw["since"]), str(raw["until"]))
        except (OSError, ValueError, KeyError, TypeError):
            return None

    # -- reading -------------------------------------------------------------------------------------
    def read(self) -> LockInfo | None:
        first_stale: LockInfo | None = None
        for candidate in self._candidate_paths():
            info = self._read_at(candidate)
            if info is None:
                continue
            if not self.is_stale(info):
                return info
            if first_stale is None:
                first_stale = info
        return first_stale

    def is_stale(self, info: LockInfo | None) -> bool:
        if info is None:
            return True
        try:
            until = datetime.fromisoformat(info.until)
        except ValueError:
            return True
        if until.tzinfo is None:
            until = until.replace(tzinfo=WIB)
        if until <= now_wib():
            return True
        # pid == 0 marks a CLI lease timed by `until`; job locks check _pid_alive so killed jobs don't linger.
        if info.pid == 0:
            return False
        return not _pid_alive(info.pid)

    def _cleanup_stale_other_paths(self, keep: Path) -> None:
        for other in self._candidate_paths():
            if other == keep:
                continue
            cur = self._read_at(other)
            if cur is not None and self.is_stale(cur):
                try:
                    other.unlink()
                except OSError:
                    pass

    # -- taking and giving back ----------------------------------------------------------------------
    def acquire(self, until: datetime | None = None, wait_s: float = 0.0) -> LockInfo:
        """Take the lock, waiting up to `wait_s` for another holder to finish. Raises LockHeld."""
        deadline = time.monotonic() + max(0.0, wait_s)
        while True:
            info = self._try_acquire(until)
            if info is not None:
                return info
            if time.monotonic() >= deadline:
                current = self.read()
                who = f"{current.holder} (pid {current.pid}, until {current.until})" if current else "another program"
                raise LockHeld(f"the phone is locked by {who}")
            time.sleep(0.5)

    def _try_acquire(self, until: datetime | None) -> LockInfo | None:
        # A lock taken after 10:00 must not be stale on the spot: allow at least half an hour from now.
        end = until or max(window_bounds()[1], now_wib() + timedelta(minutes=30))
        info = LockInfo(self.holder, self.pid, now_wib().isoformat(timespec="seconds"), end.isoformat(timespec="seconds"))
        candidates = self._candidate_paths()
        for existing_path in candidates:
            existing = self._read_at(existing_path)
            if existing is not None and not self.is_stale(existing):
                return None
        for idx, target in enumerate(candidates):
            try:
                target.parent.mkdir(parents=True, exist_ok=True)
                try:
                    fd = os.open(target, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                except FileExistsError:
                    current = self._read_at(target)
                    if not self.is_stale(current):
                        return None
                    # Stale: replace it in one step (write a temp file, then move it over the old one).
                    tmp = target.parent / f"{target.name}.{os.getpid()}.tmp"
                    try:
                        tmp.write_text(info.to_json(), encoding="utf-8")
                        os.replace(tmp, target)
                    except OSError:
                        try:
                            tmp.unlink()
                        except OSError:
                            pass
                        raise
                    self.path = target
                    self._cleanup_stale_other_paths(target)
                    return info
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    fh.write(info.to_json())
                self.path = target
                self._cleanup_stale_other_paths(target)
                return info
            except OSError:
                # A restricted process (a sandbox, a policy) may not write outside its own folder: use the
                # fallback rather than refusing to work, and say so.
                if idx + 1 >= len(candidates):
                    raise
                import logging

                nxt = candidates[idx + 1]
                # Low integrity -> LocalLow is the expected path, not a problem: say it once, quietly.
                level = logging.INFO if nxt == self._low else logging.WARNING
                logging.getLogger("robotapp").log(
                    level, "cannot write the phone lock at %s; using %s instead", target, nxt
                )
        return None

    def release(self) -> bool:
        """Give the lock back. Only the holder may release it; returns False when it was not ours."""
        released = False
        still_present = False
        for candidate in self._candidate_paths():
            current = self._read_at(candidate)
            if current is None or current.holder != self.holder or current.pid != self.pid:
                continue
            unlinked = False
            for attempt in range(3):
                try:
                    candidate.unlink()
                    released = True
                    unlinked = True
                    break
                except FileNotFoundError:
                    unlinked = True
                    break
                except OSError:
                    if attempt < 2:
                        time.sleep(0.15)
            if not unlinked:
                still_present = True
        return released and not still_present

    def held_by_me(self) -> bool:
        current = self.read()
        return bool(
            current and not self.is_stale(current) and current.holder == self.holder and current.pid == self.pid
        )

    def __enter__(self) -> "PhoneLock":
        self.acquire()
        return self

    def __exit__(self, *exc) -> None:
        self.release()


def next_window_start(moment: datetime | None = None) -> datetime:
    """When the robot may next touch the phone (today's 06:00 if it has not passed, else tomorrow's)."""
    moment = moment or now_wib()
    start, _ = window_bounds(moment.date())
    return start if moment < start else start + timedelta(days=1)

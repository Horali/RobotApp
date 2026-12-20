"""Positive playback proof and machine-replayable watch evidence for opt-in NSF2 probes.

Proves real video playback by combining:
1. Real player surface & stable creator/caption identity across the watch (no ads, no pause/loading).
2. Privacy-safe local-only central video crops captured via the existing guarded ``phone.screencap``
   at separated start / middle / end boundaries (full screenshots are deleted immediately).
3. Spatial-spread content motion across a 5x5 grid of the central video crop, rejecting static
   frames, blank screens, centered loading spinners, and caption/chrome overlay bands.
4. Optional supporting player-time progression (stalled explicit player time vetoes playback).
"""

from __future__ import annotations

import hashlib
import importlib.util
import io
import json
import os
import re
import tempfile
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable

from PIL import Image, ImageChops, ImageStat

from ..adb import ABORT_TEMP_C, MAX_TEMP_C, AdbLinkLostError, AdbPhone
from ..errors import NeedsHuman, NonRecoverableStop, RobotError
from ..post.tiktok import tiktok_package
from ..ui import Element
from ..window import LockHeld, OutsideWindow
from .base import SessionCutoff, WarmupSessionDriver
from .plan import stable_target_id
from .search_budget import normalize_app
from .seed_steer import norm_handle_strict, strip_bidi

# Privacy-safe central video crop fractions (left, top, right, bottom).
# Excludes Android status/notification bar, top chrome, right action rail, and bottom captions/nav.
SHORT_CROP_BOX: tuple[float, float, float, float] = (0.14, 0.18, 0.78, 0.64)
LONG_YOUTUBE_CROP_BOX: tuple[float, float, float, float] = (0.10, 0.10, 0.86, 0.30)

ANALYSIS_SIZE: tuple[int, int] = (160, 160)
GRID_ROWS: int = 5
GRID_COLS: int = 5

MIN_FRAME_STDDEV: float = 6.0
MIN_UNIQUE_LUMA_BINS: int = 6
MIN_SEPARATION_S: float = 0.5

CELL_MAD_THRESHOLD: float = 5.0
CELL_CHANGED_PX_DIFF: int = 12
CELL_CHANGED_PX_RATIO: float = 0.05
MIN_CHANGED_CELLS: int = 6
MIN_OUTER_RING_CELLS: int = 3
MIN_NON_BOTTOM_CELLS: int = 4
MIN_CHANGED_ROWS: int = 3
MIN_CHANGED_COLS: int = 3
MIN_OVERALL_MAD: float = 4.0

_PAUSED_EXACT_LABELS: frozenset[str] = frozenset({
    "play",
    "play video",
    "resume",
    "resume video",
    "tap to play",
    "paused",
    "video paused",
    "loading",
    "loading...",
    "buffering",
    "please wait",
})
_LOADING_RESOURCE_SUFFIXES: tuple[str, ...] = (
    ":id/reel_playback_loading_spinner",
    ":id/loading_spinner",
    ":id/buffering_progress",
)
_CAPTION_ID_SUFFIXES: tuple[str, ...] = (
    ":id/title",
    ":id/desc",
    ":id/clips_caption_text",
)
_TIME_PAIR_RE = re.compile(
    r"^\s*(?:(\d+):)?(\d{1,2}):(\d{2})\s*/\s*(?:(\d+):)?(\d{1,2}):(\d{2})\s*$"
)
_TIME_SINGLE_RE = re.compile(r"^\s*(?:(\d+):)?(\d{1,2}):(\d{2})\s*$")
_TIME_WORDS_RE = re.compile(
    r"(?:(\d+)\s+hours?\s*,?\s*)?(?:(\d+)\s+minutes?\s*,?\s*)?(?:(\d+)\s+seconds?)\s+of\s+(?:\d+\s*(?:hours?|minutes?|seconds?)[,\s]*)+",
    re.IGNORECASE,
)
_TIME_ID_HINTS: tuple[str, ...] = (
    "time_bar",
    "seek_bar",
    "player_seek",
    "current_time",
    "time_elapsed",
    "scrubber",
)

_CONTROL_STOP_EXCEPTIONS = (
    NeedsHuman,
    RobotError,
    OutsideWindow,
    LockHeld,
    SessionCutoff,
    AdbLinkLostError,
)
_DEFAULT_LIVE_USER: int = 11
_MIN_LIVE_BATTERY: int = 25
_APP_PACKAGES: dict[str, str] = {
    "instagram": "com.instagram.android",
    "youtube": "com.google.android.youtube",
}
_REPO_ROOT = Path(__file__).resolve().parents[2]
_MAIN_REPO_ROOT = _REPO_ROOT.with_name("RobotApp")
_LIVE_CROP_ROOT = _REPO_ROOT / "data" / "nichebench"
_RELATIVE_POST_TIME_RE = re.compile(
    r"^(?:just\s+now|now|today|yesterday|"
    r"\d+\s*(?:s|sec|secs|second|seconds|m|min|mins|minute|minutes|"
    r"h|hr|hrs|hour|hours|d|day|days|w|wk|wks|week|weeks|"
    r"mo|mos|mon|month|months|y|yr|yrs|year|years)(?:\s+ago)?)$",
    re.IGNORECASE,
)


@dataclass
class CropFrame:
    """Privacy-safe summary of one central video crop (image is kept in memory only)."""

    stage: str
    ts: float
    sha256: str
    luma_std: float
    unique_bins: int
    non_blank: bool
    crop_path: str = ""
    image: Image.Image | None = field(default=None, repr=False, compare=False)

    def summary(self) -> dict[str, Any]:
        return {
            "stage": self.stage,
            "ts": round(float(self.ts), 3),
            "sha256": self.sha256,
            "luma_std": round(float(self.luma_std), 3),
            "unique_bins": int(self.unique_bins),
            "non_blank": bool(self.non_blank),
            "crop_path": self.crop_path,
        }


@dataclass
class PairMotion:
    """Spatial-spread motion assessment between two separated central video crops."""

    pair: str
    dt_s: float
    overall_mad: float
    changed_cells: int
    outer_ring_cells: int
    non_bottom_cells: int
    changed_rows: int
    changed_cols: int
    passed: bool
    reason: str

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["dt_s"] = round(float(self.dt_s), 3)
        data["overall_mad"] = round(float(self.overall_mad), 3)
        return data


@dataclass
class PlaybackProofVerdict:
    """Fail-closed verdict for one observed video watch."""

    verified: bool
    reason: str
    app: str
    long_form: bool
    start_identity: tuple[str, str] | None
    end_identity: tuple[str, str] | None
    identity_stable: bool
    frames_captured: int
    middle_identity: tuple[str, str] | None = None
    pairs: list[dict[str, Any]] = field(default_factory=list)
    frame_summaries: list[dict[str, Any]] = field(default_factory=list)
    start_time_s: float | None = None
    end_time_s: float | None = None
    time_advanced: bool | None = None
    capture_errors: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "verified": bool(self.verified),
            "reason": self.reason,
            "app": self.app,
            "long_form": bool(self.long_form),
            "start_identity": list(self.start_identity) if self.start_identity else None,
            "middle_identity": list(self.middle_identity) if self.middle_identity else None,
            "end_identity": list(self.end_identity) if self.end_identity else None,
            "identity_stable": bool(self.identity_stable),
            "frames_captured": int(self.frames_captured),
            "pairs": list(self.pairs),
            "frames": list(self.frame_summaries),
            "start_time_s": self.start_time_s,
            "end_time_s": self.end_time_s,
            "time_advanced": self.time_advanced,
            "capture_errors": list(self.capture_errors),
        }


def crop_box_for(
    app: str,
    width: int,
    height: int,
    *,
    long_form: bool = False,
) -> tuple[int, int, int, int]:
    """Return pixel crop bounds (x1, y1, x2, y2) strictly inside the central video area."""
    if width <= 0 or height <= 0:
        raise ValueError(f"invalid frame dimensions: {width}x{height}")
    left_f, top_f, right_f, bottom_f = (
        LONG_YOUTUBE_CROP_BOX if app == "youtube" and long_form else SHORT_CROP_BOX
    )
    x1 = max(0, min(width - 2, int(round(width * left_f))))
    y1 = max(0, min(height - 2, int(round(height * top_f))))
    x2 = max(x1 + 2, min(width, int(round(width * right_f))))
    y2 = max(y1 + 2, min(height, int(round(height * bottom_f))))
    return (x1, y1, x2, y2)


def is_paused_or_loading(app: str, elements: list[Element], *, long_form: bool = False) -> bool:
    """True when the accessibility surface exposes a paused, stopped, or loading player state."""
    del app, long_form
    for el in elements:
        rid = el.resource_id or ""
        if rid.endswith(_LOADING_RESOURCE_SUFFIXES):
            return True
        if rid.endswith(_CAPTION_ID_SUFFIXES):
            continue
        for raw in (el.text, el.desc):
            label = " ".join((raw or "").strip().lower().split())
            if not label:
                continue
            if label in _PAUSED_EXACT_LABELS:
                return True
            if rid.endswith((":id/play_pause_button", ":id/player_control_play_pause_replay_button", ":id/reel_play_pause_button")) and label.startswith("play"):
                return True
    return False


def _hms_to_seconds(hours: str | None, minutes: str, seconds: str) -> float:
    return float((int(hours or 0) * 3600) + (int(minutes) * 60) + int(seconds))


def extract_player_time_s(elements: list[Element]) -> float | None:
    """Extract current playback position in seconds if exposed by player time controls."""
    for el in elements:
        rid = (el.resource_id or "").lower()
        if rid.endswith(_CAPTION_ID_SUFFIXES):
            continue
        is_time_control = any(hint in rid for hint in _TIME_ID_HINTS)
        for raw in (el.text, el.desc):
            text = (raw or "").strip()
            if not text:
                continue
            m_pair = _TIME_PAIR_RE.match(text)
            if m_pair:
                return _hms_to_seconds(m_pair.group(1), m_pair.group(2), m_pair.group(3))
            m_words = _TIME_WORDS_RE.search(text)
            if m_words and (is_time_control or (not rid and (el.bounds[2] - el.bounds[0]) >= 500)):
                return float(
                    int(m_words.group(1) or 0) * 3600
                    + int(m_words.group(2) or 0) * 60
                    + int(m_words.group(3) or 0)
                )
            if is_time_control:
                m_single = _TIME_SINGLE_RE.match(text)
                if m_single:
                    return _hms_to_seconds(m_single.group(1), m_single.group(2), m_single.group(3))
    return None


def _canonical_rgb(image: Image.Image) -> Image.Image:
    """Resize in color first so saved thumbnails and in-memory crops share exact pixels."""
    rgb = image.convert("RGB")
    if rgb.size != ANALYSIS_SIZE:
        rgb = rgb.resize(ANALYSIS_SIZE, Image.Resampling.BILINEAR)
    return rgb


def analyze_crop_image(
    image: Image.Image,
    *,
    stage: str,
    ts: float,
    crop_path: str = "",
) -> CropFrame:
    """Normalize a central video crop to 160x160 grayscale and compute non-blank stats."""
    gray = _canonical_rgb(image).convert("L")
    stat = ImageStat.Stat(gray)
    luma_std = float(stat.stddev[0]) if stat.stddev else 0.0
    hist = gray.histogram()
    unique_bins = sum(1 for bin_idx in range(32) if sum(hist[bin_idx * 8:(bin_idx + 1) * 8]) > 0)
    non_blank = luma_std >= MIN_FRAME_STDDEV and unique_bins >= MIN_UNIQUE_LUMA_BINS
    digest = hashlib.sha256(gray.tobytes()).hexdigest()[:16]
    return CropFrame(
        stage=stage,
        ts=float(ts),
        sha256=digest,
        luma_std=luma_std,
        unique_bins=unique_bins,
        non_blank=non_blank,
        crop_path=crop_path,
        image=gray,
    )


def _default_main_status_path() -> Path:
    try:
        from . import nichebench as bench

        return Path(bench.SHARED_DATA) / "status.json"
    except Exception:  # noqa: BLE001
        return _MAIN_REPO_ROOT / "data" / "status.json"


def _check_main_status_idle(status_path: Path | None = None) -> None:
    """Fail closed unless main RobotApp/data/status.json is readable and state == 'idle'."""
    path = status_path or _default_main_status_path()
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        raise SessionCutoff("main_busy", "main RobotApp status.json is unreadable") from exc
    if not isinstance(data, dict):
        raise SessionCutoff("main_busy", "main RobotApp status.json is invalid")
    state = str(data.get("state") or "").strip().lower()
    if state != "idle":
        job = str(data.get("job") or "unknown").strip()
        raise SessionCutoff("main_busy", f"main RobotApp is busy ({job}: {state or 'unknown'})")


def _canonical_live_package(app: str) -> str:
    try:
        norm = normalize_app(app)
    except ValueError:
        return ""
    if norm in _APP_PACKAGES:
        return _APP_PACKAGES[norm]
    if norm == "tiktok":
        return tiktok_package(_DEFAULT_LIVE_USER)
    return ""


def _resolve_expected_package(
    app: str,
    driver: Any | None,
    expected_user: int | None,
    expected_package: str | None,
    *,
    live_strict: bool = False,
) -> tuple[str, str]:
    if live_strict:
        canonical = _canonical_live_package(app)
        if not canonical:
            return "", "unknown_target_package"
        if expected_package is not None and str(expected_package).strip() != canonical:
            return "", "invalid_expected_package"
        driver_pkg = str(getattr(driver, "app_package", "") or "").strip()
        if driver_pkg and driver_pkg != canonical:
            return "", "invalid_driver_package"
        if normalize_app(app) == "tiktok":
            spec_pkg = str(getattr(getattr(driver, "spec", None), "tiktok_package", "") or "").strip()
            if spec_pkg and spec_pkg != canonical:
                return "", "invalid_driver_package"
        return canonical, ""

    if expected_package and str(expected_package).strip():
        return str(expected_package).strip(), ""
    driver_pkg = str(getattr(driver, "app_package", "") or "").strip()
    if driver_pkg:
        return driver_pkg, ""
    try:
        norm = normalize_app(app)
    except ValueError:
        return "", "unknown_target_package"
    if norm in _APP_PACKAGES:
        return _APP_PACKAGES[norm], ""
    if norm == "tiktok":
        spec_pkg = str(getattr(getattr(driver, "spec", None), "tiktok_package", "") or "").strip()
        if spec_pkg:
            return spec_pkg, ""
        user_id = _DEFAULT_LIVE_USER if expected_user is None else int(expected_user)
        return tiktok_package(user_id), ""
    return "", "unknown_target_package"


def _is_link_or_junction(path: Path) -> bool:
    try:
        if path.is_symlink():
            return True
    except OSError:
        return True
    isjunction = getattr(os.path, "isjunction", None)
    if callable(isjunction):
        try:
            if isjunction(path):
                return True
        except OSError:
            return True
    return False


def _path_strictly_inside_without_links(save_path: Path, base: Path) -> bool:
    """True only when ``save_path`` is strictly inside ``base`` with no '..' or symlink/junction hops."""
    if any(part == ".." for part in save_path.parts):
        return False
    base_resolved = base.resolve(strict=False)
    abs_raw = Path(os.path.abspath(save_path))
    resolved = save_path.resolve(strict=False)
    base_norm = os.path.normcase(str(base_resolved))
    res_norm = os.path.normcase(str(resolved))
    sep = os.sep
    if not res_norm.startswith(base_norm + sep):
        return False
    base_parts = base_resolved.parts
    abs_parts = abs_raw.parts
    if len(abs_parts) <= len(base_parts):
        return False
    if [os.path.normcase(p) for p in abs_parts[: len(base_parts)]] != [
        os.path.normcase(p) for p in base_parts
    ]:
        return False
    if _is_link_or_junction(save_path) or _is_link_or_junction(base_resolved):
        return False
    cur = base_resolved
    for part in abs_parts[len(base_parts) :]:
        cur = cur / part
        if _is_link_or_junction(cur):
            return False
    return True


def _path_is_within_repo_root(path: Path) -> bool:
    norm_path = os.path.normcase(str(path.resolve(strict=False)))
    for root in {_REPO_ROOT.resolve(strict=False), _MAIN_REPO_ROOT.resolve(strict=False)}:
        norm_root = os.path.normcase(str(root))
        if norm_path == norm_root or norm_path.startswith(norm_root + os.sep):
            return True
    return False


def _is_pytest_temp_save_path(save_path: Path) -> bool:
    for root in {_REPO_ROOT.resolve(strict=False), _MAIN_REPO_ROOT.resolve(strict=False)}:
        if not _path_strictly_inside_without_links(save_path, root):
            continue
        try:
            rel = save_path.resolve(strict=False).relative_to(root)
        except ValueError:
            continue
        if len(rel.parts) >= 2 and rel.parts[0].lower().startswith("pytest-of-"):
            return True
    return False


def _save_path_allowed(save_path: Path, *, live_strict: bool = False) -> bool:
    """Force resolved LIVE crops under worktree data/nichebench; retain temp dirs only for offline doubles."""
    if _path_strictly_inside_without_links(save_path, _LIVE_CROP_ROOT):
        return True
    if live_strict:
        return False
    temp_root = Path(tempfile.gettempdir())
    if _path_strictly_inside_without_links(save_path, temp_root):
        # The system temp directory can contain the checkout or fall back to it.
        if not _path_is_within_repo_root(save_path) or _is_pytest_temp_save_path(save_path):
            return True
    data_root = (_REPO_ROOT / "data").resolve(strict=False)
    if _path_strictly_inside_without_links(save_path, data_root):
        try:
            rel = save_path.resolve(strict=False).relative_to(data_root)
        except ValueError:
            return False
        if rel.parts and rel.parts[0].lower().startswith("offline-pytest-"):
            return True
    return False


def _run_driver_guard_readonly(driver: Any) -> None:
    """Run the ordinary driver guard without mutating the foreground app or recursing."""
    if driver is None:
        return
    if getattr(driver, "_in_capture_guard", False):
        return
    check_env = getattr(driver, "check_environment", None)
    if not callable(check_env):
        return
    if isinstance(driver, WarmupSessionDriver):
        orig_ensure_vpn = driver.ensure_vpn
        orig_close_play = driver._close_play_sheet
        driver._in_capture_guard = True
        driver.ensure_vpn = None
        driver._close_play_sheet = lambda _elements: None
        try:
            check_env()
        finally:
            driver.ensure_vpn = orig_ensure_vpn
            driver._close_play_sheet = orig_close_play
            driver._in_capture_guard = False
        return
    try:
        setattr(driver, "_in_capture_guard", True)
    except Exception:  # noqa: BLE001
        pass
    try:
        check_env()
    finally:
        try:
            setattr(driver, "_in_capture_guard", False)
        except Exception:  # noqa: BLE001
            pass


def _read_current_user(phone: Any) -> int:
    cur_fn = getattr(phone, "current_user", None)
    if callable(cur_fn):
        raw_val = cur_fn()
        if isinstance(raw_val, int):
            return raw_val
        text = str(raw_val or "").strip()
        if text.isdigit():
            return int(text)
        raise SessionCutoff("user_guard", "Android user is unreadable")
    shell_fn = getattr(phone, "shell", None)
    if callable(shell_fn):
        text = str(shell_fn("am get-current-user") or "").strip()
        if text.isdigit():
            return int(text)
        raise SessionCutoff("user_guard", "Android user is unreadable")
    raise SessionCutoff("user_guard", "Android user is unreadable")


def _check_capture_guards(
    phone: Any,
    app: str,
    *,
    stage: str,
    phase: str,
    driver: Any | None,
    expected_user: int | None,
    expected_package: str | None,
    status_path: Path | None,
    live_strict: bool,
) -> str:
    """Verify window, driver, main status, Android user, heat/battery, and foreground app."""
    guard = getattr(phone, "guard", None)
    guard_check = getattr(guard, "check", None)
    if callable(guard_check):
        guard_check(f"take a screenshot ({stage}:{phase})")
    elif live_strict:
        raise OutsideWindow("live screencap phone is missing WindowGuard")

    _run_driver_guard_readonly(driver)

    if status_path is not None or live_strict:
        _check_main_status_idle(status_path)

    spec_user = getattr(getattr(driver, "spec", None), "user", None)
    target_user: int | None
    if live_strict:
        if expected_user is not None and int(expected_user) != _DEFAULT_LIVE_USER:
            raise SessionCutoff(
                "user_guard",
                f"live capture requires Android user {_DEFAULT_LIVE_USER}, got override {expected_user}",
            )
        if spec_user is not None and int(spec_user) != _DEFAULT_LIVE_USER:
            raise SessionCutoff(
                "user_guard",
                f"live capture requires Android user {_DEFAULT_LIVE_USER}, got driver user {spec_user}",
            )
        target_user = _DEFAULT_LIVE_USER
    elif expected_user is not None:
        target_user = int(expected_user)
    elif spec_user is not None:
        target_user = int(spec_user)
    else:
        target_user = None

    if live_strict or expected_user is not None or callable(getattr(phone, "current_user", None)):
        cur_user = _read_current_user(phone)
        if target_user is not None and cur_user != target_user:
            raise SessionCutoff("user_guard", f"Android user is {cur_user}, expected {target_user}")

    battery_fn = getattr(phone, "battery", None)
    if live_strict or callable(battery_fn):
        if not callable(battery_fn):
            raise SessionCutoff("thermal_pause", "battery telemetry unavailable")
        bat = battery_fn()
        if bat is None:
            if live_strict:
                raise SessionCutoff("thermal_pause", "battery telemetry unreadable")
        else:
            temp_c = float(bat.temperature_c)
            level = int(bat.level)
            if temp_c >= ABORT_TEMP_C:
                raise NonRecoverableStop(
                    f"phone at {temp_c:.1f} C (abort >= {ABORT_TEMP_C:g} C)",
                    scope="phone",
                    kind="heat",
                )
            if temp_c >= MAX_TEMP_C:
                raise SessionCutoff("thermal_pause", f"battery at {temp_c:.1f} C (>= {MAX_TEMP_C:g} C)")
            if level < _MIN_LIVE_BATTERY:
                raise NonRecoverableStop(f"battery low ({level} %)", scope="phone", kind="battery")

    fore_fn = getattr(phone, "fore_app", None)
    if live_strict or expected_package is not None or callable(fore_fn):
        target_pkg, pkg_err = _resolve_expected_package(
            app,
            driver,
            target_user,
            expected_package,
            live_strict=live_strict,
        )
        if pkg_err or not target_pkg:
            return f"{stage}:{phase}_{pkg_err or 'unknown_target_package'}"
        if not callable(fore_fn):
            return f"{stage}:{phase}_foreground_unreadable"
        fore_pkg, fore_user = fore_fn()
        if target_user is not None and int(fore_user) != target_user:
            raise SessionCutoff("user_guard", f"foreground user is {fore_user}, expected {target_user}")
        actual_pkg = str(fore_pkg or "").strip()
        if actual_pkg != target_pkg:
            kind = "wrong_foreground_app" if phase == "pre" else "foreground_drift"
            return f"{stage}:{kind}:{actual_pkg or 'unknown'}"

    return ""


def capture_central_crop(
    phone: Any,
    app: str,
    *,
    stage: str,
    ts: float,
    long_form: bool = False,
    save_path: Path | None = None,
    rel_root: Path | None = None,
    driver: Any | None = None,
    expected_user: int | None = None,
    expected_package: str | None = None,
    status_path: Path | None = None,
    require_live_guards: bool | None = None,
) -> tuple[CropFrame | None, str]:
    """Capture a privacy-safe central video crop with pre/post live guards and in-memory bytes.

    Live ``AdbPhone`` instances always use in-memory ``screencap_bytes`` (never writing a raw
    screenshot to disk) and always enforce user, foreground app, heat/battery, main status, and
    window/driver guards before and after capture. Explicit synthetic test doubles that only
    implement ``screencap(path)`` remain supported for offline unit tests.
    """
    is_live_phone = isinstance(phone, AdbPhone)
    live_strict = bool(is_live_phone or require_live_guards is True)

    if save_path is not None and not _save_path_allowed(save_path, live_strict=live_strict):
        return None, f"{stage}:unsafe_save_path"

    try:
        pre_err = _check_capture_guards(
            phone,
            app,
            stage=stage,
            phase="pre",
            driver=driver,
            expected_user=expected_user,
            expected_package=expected_package,
            status_path=status_path,
            live_strict=live_strict,
        )
        if pre_err:
            return None, pre_err

        screencap_bytes = getattr(phone, "screencap_bytes", None)
        if callable(screencap_bytes):
            raw_bytes = screencap_bytes()
            if not raw_bytes:
                return None, f"{stage}:empty_screencap"
            with Image.open(io.BytesIO(raw_bytes)) as full_img:
                width, height = full_img.size
                box = crop_box_for(app, width, height, long_form=long_form)
                cropped = full_img.crop(box).convert("RGB")
        elif is_live_phone:
            return None, f"{stage}:screencap_bytes_unavailable"
        else:
            screencap = getattr(phone, "screencap", None)
            if not callable(screencap):
                return None, f"{stage}:screencap_unavailable"
            with tempfile.TemporaryDirectory(prefix="nsf2-crop-") as tmp_dir:
                raw_path = Path(tmp_dir) / "raw.png"
                screencap(raw_path)
                if not raw_path.is_file() or raw_path.stat().st_size == 0:
                    return None, f"{stage}:empty_screencap"
                with Image.open(raw_path) as full_img:
                    width, height = full_img.size
                    box = crop_box_for(app, width, height, long_form=long_form)
                    cropped = full_img.crop(box).convert("RGB")

        post_err = _check_capture_guards(
            phone,
            app,
            stage=stage,
            phase="post",
            driver=driver,
            expected_user=expected_user,
            expected_package=expected_package,
            status_path=status_path,
            live_strict=live_strict,
        )
        if post_err:
            return None, post_err

        thumb = _canonical_rgb(cropped)
        saved_rel = ""
        if save_path is not None:
            save_path.parent.mkdir(parents=True, exist_ok=True)
            thumb.save(save_path, format="PNG", optimize=True)
            if rel_root is not None:
                try:
                    saved_rel = save_path.relative_to(rel_root).as_posix()
                except ValueError:
                    saved_rel = save_path.name
            else:
                saved_rel = save_path.name
        frame = analyze_crop_image(thumb, stage=stage, ts=ts, crop_path=saved_rel)
        return frame, ""
    except _CONTROL_STOP_EXCEPTIONS:
        raise
    except Exception as exc:  # noqa: BLE001 - fail closed on non-control capture/decode failure
        return None, f"{stage}:{type(exc).__name__}"


def compare_crop_pair(
    a: CropFrame,
    b: CropFrame,
    *,
    pair: str,
    min_gap_s: float = MIN_SEPARATION_S,
) -> PairMotion:
    """Check whether two separated crops show spatially broad video content motion."""
    dt_s = float(b.ts) - float(a.ts)
    if dt_s < min_gap_s:
        return PairMotion(pair, dt_s, 0.0, 0, 0, 0, 0, 0, False, "frames_not_separated")
    if not a.non_blank or not b.non_blank:
        return PairMotion(pair, dt_s, 0.0, 0, 0, 0, 0, 0, False, "blank_frame")
    if a.image is None or b.image is None:
        return PairMotion(pair, dt_s, 0.0, 0, 0, 0, 0, 0, False, "missing_frame_image")

    diff = ImageChops.difference(a.image, b.image)
    overall_mad = float(ImageStat.Stat(diff).mean[0])

    width, height = diff.size
    cell_w = width // GRID_COLS
    cell_h = height // GRID_ROWS
    cell_area = max(1, cell_w * cell_h)

    changed_cells = 0
    outer_ring_cells = 0
    non_bottom_cells = 0
    rows_hit: set[int] = set()
    cols_hit: set[int] = set()

    for r in range(GRID_ROWS):
        y1 = r * cell_h
        y2 = (r + 1) * cell_h if r < GRID_ROWS - 1 else height
        for c in range(GRID_COLS):
            x1 = c * cell_w
            x2 = (c + 1) * cell_w if c < GRID_COLS - 1 else width
            cell = diff.crop((x1, y1, x2, y2))
            cell_mad = float(ImageStat.Stat(cell).mean[0])
            if cell_mad < CELL_MAD_THRESHOLD:
                continue
            hist = cell.histogram()
            changed_px = sum(hist[CELL_CHANGED_PX_DIFF:])
            if (changed_px / cell_area) < CELL_CHANGED_PX_RATIO:
                continue
            changed_cells += 1
            rows_hit.add(r)
            cols_hit.add(c)
            if r in (0, GRID_ROWS - 1) or c in (0, GRID_COLS - 1):
                outer_ring_cells += 1
            if r < GRID_ROWS - 1:
                non_bottom_cells += 1

    changed_rows = len(rows_hit)
    changed_cols = len(cols_hit)

    if changed_cells == 0 or overall_mad < MIN_OVERALL_MAD:
        reason = "static_frames"
        passed = False
    elif changed_rows < MIN_CHANGED_ROWS:
        reason = "overlay_band_motion"
        passed = False
    elif changed_cols < MIN_CHANGED_COLS:
        reason = "edge_chrome_motion"
        passed = False
    elif outer_ring_cells < MIN_OUTER_RING_CELLS:
        reason = "spinner_or_localized_motion"
        passed = False
    elif non_bottom_cells < MIN_NON_BOTTOM_CELLS:
        reason = "overlay_band_motion"
        passed = False
    elif changed_cells < MIN_CHANGED_CELLS:
        reason = "insufficient_motion_area"
        passed = False
    else:
        reason = "ok"
        passed = True

    return PairMotion(
        pair=pair,
        dt_s=dt_s,
        overall_mad=overall_mad,
        changed_cells=changed_cells,
        outer_ring_cells=outer_ring_cells,
        non_bottom_cells=non_bottom_cells,
        changed_rows=changed_rows,
        changed_cols=changed_cols,
        passed=passed,
        reason=reason,
    )


def evaluate_playback_proof(
    *,
    app: str,
    long_form: bool,
    start_identity: tuple[str, str] | None,
    end_identity: tuple[str, str] | None,
    frames: list[CropFrame],
    middle_identity: tuple[str, str] | None = None,
    ad_detected: bool = False,
    real_player: bool = True,
    paused_or_loading: bool = False,
    start_time_s: float | None = None,
    end_time_s: float | None = None,
    capture_errors: list[str] | None = None,
    min_gap_s: float = MIN_SEPARATION_S,
) -> PlaybackProofVerdict:
    """Fail-closed playback proof combining player state, stable identity, and separated motion."""
    errors = list(capture_errors or [])
    summaries = [f.summary() for f in frames]
    identity_stable = bool(
        start_identity is not None
        and middle_identity is not None
        and end_identity is not None
        and start_identity == middle_identity == end_identity
    )

    time_advanced: bool | None = None
    if start_time_s is not None and end_time_s is not None:
        if long_form:
            time_advanced = bool(end_time_s > start_time_s)
        else:
            # Short looping clips (YT Shorts / IG Reels / TikTok) can wrap end_time_s < start_time_s;
            # identical timestamps still veto as player_time_stalled, and visual motion checks still gate below.
            time_advanced = bool(end_time_s != start_time_s)

    def fail(reason: str, pairs: list[dict[str, Any]] | None = None) -> PlaybackProofVerdict:
        return PlaybackProofVerdict(
            verified=False,
            reason=reason,
            app=app,
            long_form=long_form,
            start_identity=start_identity,
            middle_identity=middle_identity,
            end_identity=end_identity,
            identity_stable=identity_stable,
            frames_captured=len(frames),
            pairs=pairs or [],
            frame_summaries=summaries,
            start_time_s=start_time_s,
            end_time_s=end_time_s,
            time_advanced=time_advanced,
            capture_errors=errors,
        )

    if ad_detected:
        return fail("ad_detected")
    if not real_player:
        return fail("not_real_player")
    if paused_or_loading:
        return fail("paused_or_loading")
    if start_identity is None or middle_identity is None or end_identity is None:
        return fail("identity_unreadable")
    if not identity_stable:
        return fail("identity_changed")
    if len(frames) < 3:
        return fail("insufficient_frames")
    if any(not f.non_blank for f in frames):
        return fail("blank_frame")
    if time_advanced is False:
        return fail("player_time_stalled")

    pair_1 = compare_crop_pair(frames[0], frames[1], pair="start->middle", min_gap_s=min_gap_s)
    pair_2 = compare_crop_pair(frames[1], frames[2], pair="middle->end", min_gap_s=min_gap_s)
    pair_dicts = [pair_1.to_dict(), pair_2.to_dict()]

    if not pair_1.passed:
        return fail(pair_1.reason, pairs=pair_dicts)
    if not pair_2.passed:
        return fail(pair_2.reason, pairs=pair_dicts)

    return PlaybackProofVerdict(
        verified=True,
        reason="verified_motion_and_identity",
        app=app,
        long_form=long_form,
        start_identity=start_identity,
        middle_identity=middle_identity,
        end_identity=end_identity,
        identity_stable=True,
        frames_captured=len(frames),
        pairs=pair_dicts,
        frame_summaries=summaries,
        start_time_s=start_time_s,
        end_time_s=end_time_s,
        time_advanced=time_advanced,
        capture_errors=errors,
    )


def _stable_tiktok_post_time(post_time: str) -> str:
    """Drop rolling relative timestamps (e.g. '59m ago' -> '1h ago') so the same video keeps one ID."""
    clean = " ".join(strip_bidi(post_time or "").lstrip("·•-–—| ").split()).casefold()
    if not clean or _RELATIVE_POST_TIME_RE.fullmatch(clean):
        return ""
    return clean


def stable_watch_id(
    platform: str,
    author: str,
    caption: str,
    *,
    post_time: str = "",
    music_text: str = "",
) -> str:
    """Deterministic unique ID for a watched item (empty string when unidentifiable)."""
    clean_author = norm_handle_strict(author)
    clean_caption = " ".join((caption or "").split())
    if not clean_author or not clean_caption:
        return ""
    if platform == "tiktok":
        stable_pt = _stable_tiktok_post_time(post_time)
        clean_music = " ".join(strip_bidi(music_text or "").split()).casefold()
        parts = [clean_caption]
        if stable_pt:
            parts.append(f"pt:{stable_pt}")
        if clean_music:
            parts.append(f"m:{clean_music}")
        key_caption = "|".join(parts)
    else:
        key_caption = clean_caption
    return stable_target_id(platform, clean_author, key_caption)


def read_app_search_reservations(ledger_path: Path | None, app: str) -> list[dict[str, Any]]:
    """Read search reservation entries for ``app`` from the persistent ledger without failing open."""
    if ledger_path is None:
        return []
    try:
        norm = normalize_app(app)
        raw = json.loads(Path(ledger_path).read_text(encoding="utf-8"))
    except (FileNotFoundError, OSError, ValueError):
        return []
    entries = raw.get("entries") if isinstance(raw, dict) else raw
    if not isinstance(entries, list):
        return []
    out: list[dict[str, Any]] = []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        try:
            entry_app = normalize_app(str(entry.get("app") or ""))
        except ValueError:
            continue
        if entry_app == norm:
            out.append(entry)
    return out


def score_session_metrics(metric_events: list[dict[str, Any]]) -> dict[str, Any]:
    """Score chronological search/watch events using ``tools.nsf2_metrics.score``."""
    try:
        from tools.nsf2_metrics import score as nsf2_score
    except ImportError:
        metrics_path = Path(__file__).resolve().parents[2] / "tools" / "nsf2_metrics.py"
        spec = importlib.util.spec_from_file_location("nsf2_metrics", metrics_path)
        if spec is None or spec.loader is None:
            raise RuntimeError(f"could not load {metrics_path}")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        nsf2_score = module.score
    return nsf2_score(metric_events)


class PlaybackProofObserver:
    """Guarded sleep-boundary observer capturing start/middle/end central video crops."""

    def __init__(
        self,
        phone: Any,
        app: str,
        *,
        clock: Callable[[], float],
        crop_dir: Path | None = None,
        rel_root: Path | None = None,
        min_gap_s: float = MIN_SEPARATION_S,
        expected_user: int | None = None,
        expected_package: str | None = None,
        status_path: Path | None = None,
        require_live_guards: bool | None = None,
    ) -> None:
        self.phone = phone
        self.app = app
        self.clock = clock
        self.crop_dir = crop_dir
        self.rel_root = rel_root
        self.min_gap_s = float(min_gap_s)
        self.expected_user = expected_user
        self.expected_package = expected_package
        self.status_path = status_path
        self.require_live_guards = require_live_guards
        self._watch_seq = 0
        self._observing = False

    def _crop_path(self, watch_idx: int, stage: str) -> Path | None:
        if self.crop_dir is None:
            return None
        return self.crop_dir / f"watch-{watch_idx:03d}-{stage}.png"

    def observe_watch(
        self,
        driver: Any,
        watch_fn: Callable[[float], float],
        seconds: float,
        *,
        long_form: bool,
        start_state: dict[str, Any],
        read_end_state: Callable[[], dict[str, Any]],
    ) -> tuple[float, PlaybackProofVerdict, dict[str, Any]]:
        """Run ``watch_fn(seconds)`` while capturing guarded start/middle/end crops."""
        if self._observing:
            raise RuntimeError("recursive playback observation is forbidden")
        self._observing = True
        try:
            self._watch_seq += 1
            watch_idx = self._watch_seq
            frames: list[CropFrame] = []
            errors: list[str] = []

            start_ok = (
                not start_state.get("ad_detected")
                and bool(start_state.get("real_player"))
                and not start_state.get("paused_or_loading")
                and start_state.get("identity") is not None
            )

            def capture_stage(stage: str) -> None:
                frame, err = capture_central_crop(
                    self.phone,
                    self.app,
                    stage=stage,
                    ts=self.clock(),
                    long_form=long_form,
                    save_path=self._crop_path(watch_idx, stage),
                    rel_root=self.rel_root,
                    driver=driver,
                    expected_user=self.expected_user,
                    expected_package=self.expected_package,
                    status_path=self.status_path,
                    require_live_guards=self.require_live_guards,
                )
                if frame is not None:
                    frames.append(frame)
                elif err:
                    errors.append(err)

            if start_ok and seconds > 0:
                capture_stage("start")

            base_sleep = driver.sleep
            watch_start_t = self.clock()
            slept_s = 0.0
            middle_attempted = False
            middle_state: dict[str, Any] | None = None

            def read_state_safe(stage_name: str) -> dict[str, Any]:
                try:
                    raw = read_end_state()
                except _CONTROL_STOP_EXCEPTIONS:
                    raise
                except Exception as exc:  # noqa: BLE001
                    errors.append(f"{stage_name}:state_read_{type(exc).__name__}")
                    return {
                        "identity": None,
                        "ad_detected": False,
                        "real_player": False,
                        "paused_or_loading": False,
                        "player_time_s": None,
                    }
                if not isinstance(raw, dict):
                    errors.append(f"{stage_name}:state_unreadable")
                    return {
                        "identity": None,
                        "ad_detected": False,
                        "real_player": False,
                        "paused_or_loading": False,
                        "player_time_s": None,
                    }
                return raw

            def capture_middle() -> None:
                nonlocal middle_attempted, middle_state
                if middle_attempted or not start_ok:
                    return
                middle_attempted = True
                # Restore base_sleep during guarded capture so no guard can recurse into observed_sleep.
                prev_sleep = driver.sleep
                driver.sleep = base_sleep
                try:
                    capture_stage("middle")
                    middle_state = read_state_safe("middle")
                finally:
                    driver.sleep = prev_sleep

            def observed_sleep(chunk: float) -> None:
                nonlocal slept_s
                if chunk <= 0:
                    base_sleep(chunk)
                    return
                raw_target = getattr(driver, "_watch_target_s", None)
                eff_s = min(seconds, float(raw_target)) if (raw_target is not None and float(raw_target) > 0) else seconds
                elapsed_before = max(slept_s, self.clock() - watch_start_t)
                should_split = (
                    start_ok
                    and not middle_attempted
                    and eff_s > 0
                    and elapsed_before < eff_s * 0.4
                    and (elapsed_before + chunk) >= eff_s * 0.85
                    and chunk >= (2.0 * self.min_gap_s)
                )
                if should_split:
                    first_half = chunk / 2.0
                    base_sleep(first_half)
                    slept_s += first_half
                    capture_middle()
                    base_sleep(chunk - first_half)
                    slept_s += (chunk - first_half)
                    return
                base_sleep(chunk)
                slept_s += chunk
                elapsed_after = max(slept_s, self.clock() - watch_start_t)
                if start_ok and not middle_attempted and eff_s > 0 and elapsed_after >= eff_s * 0.4:
                    capture_middle()

            prev_proof_active = getattr(driver, "_playback_proof_active", False)
            driver._playback_proof_active = True
            driver.sleep = observed_sleep
            try:
                spent = watch_fn(seconds)
                if start_ok and seconds > 0 and not middle_attempted:
                    capture_middle()
            finally:
                driver.sleep = base_sleep
                driver._playback_proof_active = prev_proof_active

            if start_ok and len(frames) == 2:
                gap = self.clock() - frames[-1].ts
                if gap < self.min_gap_s + 0.1:
                    base_sleep(self.min_gap_s + 0.15 - gap)
            if start_ok and seconds > 0:
                capture_stage("end")

            end_state = read_state_safe("end")
            ad_detected = bool(
                start_state.get("ad_detected")
                or (middle_state is not None and middle_state.get("ad_detected"))
                or end_state.get("ad_detected")
            )
            real_player = bool(
                start_state.get("real_player")
                and (True if (middle_state is None and not start_ok) else bool(middle_state and middle_state.get("real_player")))
                and end_state.get("real_player")
            )
            paused_or_loading = bool(
                start_state.get("paused_or_loading")
                or (middle_state is not None and middle_state.get("paused_or_loading"))
                or end_state.get("paused_or_loading")
            )
            verdict = evaluate_playback_proof(
                app=self.app,
                long_form=long_form,
                start_identity=start_state.get("identity"),
                middle_identity=middle_state.get("identity") if middle_state is not None else None,
                end_identity=end_state.get("identity"),
                frames=frames,
                ad_detected=ad_detected,
                real_player=real_player,
                paused_or_loading=paused_or_loading,
                start_time_s=start_state.get("player_time_s"),
                end_time_s=end_state.get("player_time_s"),
                capture_errors=errors,
                min_gap_s=self.min_gap_s,
            )
            return spent, verdict, end_state
        finally:
            self._observing = False

"""Upload progress tracking for TikTok, Instagram, and YouTube posts (P1 + P4).

Proven on 2026-12-07: Android pauses background users' uploads the moment a space leaves the front,
and streaming feed video (`engage`) starves uploads on a slow VPN. Every poster therefore waits
until the upload itself is confirmed done — checking both in-app UI and Android's notification
records — scales its timeout to file size, and extends waits/holds while bytes or percentage move.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Iterable

from .window import WIB

DEFAULT_BASE_TIMEOUT_S = 300.0
DEFAULT_FLOOR_KBPS = 25.0
DEFAULT_MAX_TIMEOUT_S = 1200.0
DEFAULT_HARD_MAX_S = 2400.0
MIN_MOVING_BYTES = 16 * 1024  # 16 KB delta between samples counts as active upload progress
AT_100_REAL_TX_BYTES = 256 * 1024  # 256 KB burst distinguishes real upload data from feed ACKs at 100%
STUCK_100_DONE_S = 60.0  # sticky "Uploading... 100%" with no real TX burst for 60 s = done

_DONE_PHRASES = (
    "upload complete",
    "uploaded to your videos",
    "ready to watch",
    "short uploaded",
    "short posted",
    "video uploaded",
    "video posted",
    "your video is live",
    "your reel has been shared",
    "reel shared",
    "your reel was shared",
    "posted to reels",
)

_ACTIVE_PHRASES = (
    "uploading",
    "posting",
    "processing",
    "preparing",
    "finishing up",
    "being uploaded",
    "% uploaded",
    "reel uploading",
)

_UPLOAD_CONTEXT_WORDS = ("upload", "post", "reel", "short", "video", "publish", "sharing", "process")
_PCT_RE = re.compile(r"(?<!\d)(\d{1,3}(?:\.\d+)?)\s*%")
_DONE_POSTED_RE = re.compile(r"\b(?:posted|shared|uploaded)\b")
_NOT_POSTED_RE = re.compile(r"\b(?:not|failed|couldn't|could not|unable to)\s+(?:be\s+)?(?:posted|shared|uploaded)\b")


@dataclass(frozen=True)
class UploadStatus:
    """Snapshot of one app's upload notification state."""

    active: bool = False
    done: bool = False
    progress_pct: float | None = None
    detail: str = ""
    source: str = ""


def upload_timeout_s(
    video: Path | None,
    *,
    base_s: float = DEFAULT_BASE_TIMEOUT_S,
    floor_kbps: float = DEFAULT_FLOOR_KBPS,
    max_s: float = DEFAULT_MAX_TIMEOUT_S,
) -> float:
    """Scale upload wait timeout to video file size so larger clips do not time out on a slow VPN."""
    if video is None:
        return base_s
    try:
        path = Path(video)
        if not path.is_file():
            return base_s
        size_bytes = path.stat().st_size
    except OSError:
        return base_s
    if size_bytes <= 0 or floor_kbps <= 0:
        return base_s
    scaled = (size_bytes / (floor_kbps * 1024.0)) + 120.0
    return max(base_s, min(max_s, round(scaled, 1)))


def hard_timeout_s(
    video: Path | None,
    *,
    base_s: float = DEFAULT_BASE_TIMEOUT_S,
    floor_kbps: float = DEFAULT_FLOOR_KBPS,
    max_s: float = DEFAULT_HARD_MAX_S,
) -> float:
    """Hard ceiling when extending an upload wait while bytes or progress are still moving."""
    soft = upload_timeout_s(video, base_s=base_s, floor_kbps=floor_kbps)
    return min(max_s, max(soft * 2.0, 900.0))


def compute_upload_deadlines(
    video: Path | None,
    *,
    started_at: float,
    base_s: float = DEFAULT_BASE_TIMEOUT_S,
    max_wait_s: float | None = None,
    must_finish_by: datetime | None = None,
    now_dt: datetime | None = None,
) -> tuple[float, float]:
    """Return `(soft_deadline, hard_deadline)` on the monotonic clock, bounded by `max_wait_s` and `must_finish_by`."""
    soft_s = upload_timeout_s(video, base_s=base_s)
    hard_s = hard_timeout_s(video, base_s=base_s)
    if max_wait_s is not None and max_wait_s > 0:
        hard_s = min(hard_s, float(max_wait_s))
        soft_s = min(soft_s, hard_s)
    if must_finish_by is not None:
        ref = now_dt or datetime.now(WIB)
        local_ref = ref.astimezone(WIB) if ref.tzinfo else ref.replace(tzinfo=WIB)
        mfb = must_finish_by.astimezone(WIB) if must_finish_by.tzinfo else must_finish_by.replace(tzinfo=WIB)
        rem_s = max(0.0, (mfb - local_ref).total_seconds())
        hard_s = min(hard_s, rem_s)
        soft_s = min(soft_s, hard_s)
    return started_at + soft_s, started_at + hard_s


def parse_progress_pct(text: str) -> float | None:
    """Extract a 0..100 percentage from upload progress text (e.g. '42% uploaded')."""
    if not text:
        return None
    for match in _PCT_RE.finditer(text):
        try:
            val = float(match.group(1))
        except ValueError:
            continue
        if 0.0 <= val <= 100.0:
            return round(val, 1)
    return None


def _extract_notif_fields(lines: list[str]) -> tuple[str, int | None, int | None, bool]:
    text_parts: list[str] = []
    progress: int | None = None
    progress_max: int | None = None
    indeterminate = False

    for line in lines:
        stripped = line.strip()
        if any(k in stripped for k in ("android.title=", "android.text=", "android.bigText=", "android.subText=", "tickerText=")):
            _, _, rhs = stripped.partition("=")
            cleaned = re.sub(r"^(?:String|CharSequence|SpannableString)\s*\((.*)\)\s*$", r"\1", rhs.strip())
            if cleaned and cleaned.lower() != "null":
                text_parts.append(cleaned)
        if "android.progress=" in stripped:
            m = re.search(r"android\.progress=(?:Integer\s*\()?(-?\d+)", stripped)
            if m:
                progress = int(m.group(1))
        if "android.progressMax=" in stripped:
            m = re.search(r"android\.progressMax=(?:Integer\s*\()?(-?\d+)", stripped)
            if m:
                progress_max = int(m.group(1))
        if "android.progressIndeterminate=" in stripped:
            indeterminate = "true" in stripped.lower()

    return " ".join(text_parts).strip(), progress, progress_max, indeterminate


def _classify_notif_block(lines: list[str]) -> UploadStatus | None:
    raw_text, progress, progress_max, indeterminate = _extract_notif_fields(lines)
    low = raw_text.lower()
    if not low and progress is None and not indeterminate:
        return None

    has_upload_context = any(w in low for w in _UPLOAD_CONTEXT_WORDS)
    pct = parse_progress_pct(raw_text)
    if pct is None and progress is not None and progress_max is not None and progress_max > 0 and 0 <= progress <= progress_max:
        pct = round(100.0 * progress / progress_max, 1)

    has_done = (
        any(phrase in low for phrase in _DONE_PHRASES)
        or (has_upload_context and bool(_DONE_POSTED_RE.search(low)) and not bool(_NOT_POSTED_RE.search(low)))
    )
    scrubbed = low
    for phrase in _DONE_PHRASES:
        scrubbed = scrubbed.replace(phrase, " ")

    has_active_phrase = any(phrase in scrubbed for phrase in _ACTIVE_PHRASES)
    has_active_bar = (
        has_upload_context
        and (
            (progress is not None and progress_max is not None and progress_max > 0 and 0 <= progress < progress_max)
            or indeterminate
        )
    )
    if has_active_phrase or has_active_bar:
        return UploadStatus(
            active=True,
            done=False,
            progress_pct=pct,
            detail=raw_text[:120] or (f"{pct:.0f}%" if pct is not None else "uploading"),
            source="notification",
        )
    if has_done:
        return UploadStatus(
            active=False,
            done=True,
            progress_pct=100.0 if pct is None else pct,
            detail=raw_text[:120],
            source="notification",
        )
    return None


def parse_upload_notifications(dump: str, package: str, user: int | None = None) -> UploadStatus:
    """Inspect `dumpsys notification --noredact` for an active or completed upload by `package`."""
    if not dump or not package:
        return UploadStatus()

    blocks: list[list[str]] = []
    cur: list[str] = []
    in_pkg = False
    for line in dump.splitlines():
        if "NotificationRecord(" in line:
            if in_pkg and cur:
                blocks.append(cur)
            matches_pkg = f"pkg={package}" in line
            if matches_pkg and user is not None:
                um = re.search(r"user=UserHandle\{(\d+)\}", line)
                if um is not None and int(um.group(1)) != user:
                    matches_pkg = False
            in_pkg = matches_pkg
            cur = [line] if in_pkg else []
        elif in_pkg:
            cur.append(line)
    if in_pkg and cur:
        blocks.append(cur)

    active_hit: UploadStatus | None = None
    done_hit: UploadStatus | None = None
    for block in blocks:
        status = _classify_notif_block(block)
        if status is None:
            continue
        if status.active:
            if active_hit is None or (status.progress_pct is not None and active_hit.progress_pct is None):
                active_hit = status
        elif status.done and done_hit is None:
            done_hit = status

    # An active upload always beats an older completed notification from the same package.
    if active_hit is not None:
        return active_hit
    if done_hit is not None:
        return done_hit
    return UploadStatus()


def read_upload_notifications(phone, package: str, user: int | None = None) -> UploadStatus:
    """Query the phone's notifications safely; returns inactive UploadStatus if unavailable."""
    if phone is None or not package:
        return UploadStatus()
    try:
        dump = phone.shell("dumpsys notification --noredact", timeout=15)
    except Exception:  # noqa: BLE001 - unreadable notification service must not abort an upload wait
        return UploadStatus()
    return parse_upload_notifications(dump or "", package, user=user)


def parse_tx_bytes(proc_net_dev: str, *, prefer_vpn: bool = False) -> int | None:
    """Parse transmit bytes from `/proc/net/dev` (tun* first in VPN spaces, else wlan0/eth0)."""
    if not proc_net_dev:
        return None
    counters: dict[str, int] = {}
    for line in proc_net_dev.splitlines():
        if ":" not in line:
            continue
        iface, _, rest = line.partition(":")
        name = iface.strip()
        cols = rest.split()
        if len(cols) < 9:
            continue
        try:
            counters[name] = int(cols[8])
        except ValueError:
            continue
    if not counters:
        return None
    if prefer_vpn:
        tun_ifaces = sorted(k for k in counters if k.startswith("tun"))
        for name in tun_ifaces:
            if counters[name] >= 0:
                return counters[name]
    for name in ("wlan0", "eth0", "rmnet0"):
        if name in counters:
            return counters[name]
    return None


def read_tx_bytes(phone, user: int = 0) -> int | None:
    """Read current TX byte counter from the phone's active network interface."""
    if phone is None:
        return None
    try:
        raw = phone.shell("cat /proc/net/dev", timeout=10)
    except Exception:  # noqa: BLE001
        return None
    return parse_tx_bytes(raw or "", prefer_vpn=(user != 0))


class UploadProgressTracker:
    """Tracks upload notifications, UI upload text, percentage, and TX bytes over time."""

    def __init__(
        self,
        *,
        min_moving_bytes: int = MIN_MOVING_BYTES,
        stuck_100_s: float = STUCK_100_DONE_S,
    ) -> None:
        self.min_moving_bytes = int(min_moving_bytes)
        self.stuck_100_s = max(0.0, float(stuck_100_s))
        self.last_tx: int | None = None
        self.total_tx_delta: int = 0
        self.last_pct: float | None = None
        self.last_moved_at: float | None = None
        self.at_100_since: float | None = None
        self.saw_active: bool = False

    def sample(
        self,
        phone,
        packages: Iterable[str],
        user: int,
        *,
        now: float | None = None,
        ui_active: bool = False,
        ui_done: bool = False,
        ui_text: str = "",
    ) -> dict[str, object]:
        t = time.monotonic() if now is None else now
        pkg_list = [p for p in packages if p]

        notif_active = False
        notif_done = False
        notif_pct: float | None = None
        detail = ""

        # Read dumpsys notification once per sample even if watching several packages.
        dump = ""
        if phone is not None and pkg_list:
            try:
                dump = phone.shell("dumpsys notification --noredact", timeout=15) or ""
            except Exception:  # noqa: BLE001
                dump = ""
        if dump:
            for pkg in pkg_list:
                st = parse_upload_notifications(dump, pkg, user=user)
                if st.active:
                    notif_active = True
                    if st.progress_pct is not None:
                        notif_pct = st.progress_pct
                    if st.detail and not detail:
                        detail = st.detail
                elif st.done:
                    notif_done = True
                    if st.detail and not detail:
                        detail = st.detail

        ui_pct = parse_progress_pct(ui_text) if ui_text else None
        pct = notif_pct if notif_pct is not None else ui_pct

        tx_now = read_tx_bytes(phone, user=user)
        delta_bytes = 0
        if tx_now is not None:
            if self.last_tx is not None and tx_now >= self.last_tx:
                delta_bytes = tx_now - self.last_tx
                self.total_tx_delta += delta_bytes
            self.last_tx = tx_now

        pct_advanced = pct is not None and (self.last_pct is None or pct > self.last_pct)
        if pct is not None and (self.last_pct is None or pct >= self.last_pct):
            self.last_pct = pct

        active = bool(ui_active or notif_active)
        done = bool((ui_done or notif_done) and not active)
        at_100 = pct is not None and pct >= 100.0
        sticky_100_done = False

        # 2026-12-08: TikTok can leave a sticky "Uploading... 100%" notification in the shade after
        # the video is already live, while For You feed playback causes small (16-55 KB) TX ACKs.
        # At 100%, require a real upload burst (>= 256 KB) to count as moving; if stuck at 100% for
        # `stuck_100_s` with no burst, treat the sticky notification as done.
        if active and at_100:
            if self.at_100_since is None or delta_bytes >= AT_100_REAL_TX_BYTES:
                self.at_100_since = t
            elif self.stuck_100_s > 0 and (t - self.at_100_since) >= self.stuck_100_s:
                sticky_100_done = True
                active = False
                notif_active = False
                done = True
        else:
            self.at_100_since = None

        bytes_threshold = AT_100_REAL_TX_BYTES if at_100 else self.min_moving_bytes
        bytes_moving = delta_bytes >= bytes_threshold
        moving = False if sticky_100_done else bool(bytes_moving or pct_advanced)

        if active:
            self.saw_active = True
        if moving:
            self.last_moved_at = t

        return {
            "active": active,
            "notif_active": notif_active,
            "done": done,
            "sticky_100_done": sticky_100_done,
            "moving": moving,
            "progress_pct": pct,
            "tx_kb_delta": round(delta_bytes / 1024.0, 1),
            "tx_kb_total": round(self.total_tx_delta / 1024.0, 1),
            "detail": detail,
        }

    def recently_moving(self, now: float, grace_s: float = 90.0) -> bool:
        return self.last_moved_at is not None and (now - self.last_moved_at) <= grace_s


def beat_fields(snapshot: dict[str, object] | None) -> dict[str, object]:
    """Extract compact progress/bytes fields suitable for a `holding` or `waiting for upload` beat."""
    if not snapshot:
        return {}
    out: dict[str, object] = {}
    if snapshot.get("progress_pct") is not None:
        out["progress_pct"] = snapshot["progress_pct"]
    if snapshot.get("tx_kb_delta"):
        out["tx_kb_delta"] = snapshot["tx_kb_delta"]
    if snapshot.get("tx_kb_total"):
        out["tx_kb_total"] = snapshot["tx_kb_total"]
    if snapshot.get("active"):
        out["upload_active"] = True
    if snapshot.get("detail"):
        out["upload_detail"] = snapshot["detail"]
    return out

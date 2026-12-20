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

from . import gates
from .adb import batch_shell
from .window import WIB

DEFAULT_BASE_TIMEOUT_S = 300.0
DEFAULT_FLOOR_KBPS = 25.0
DEFAULT_MAX_TIMEOUT_S = 1200.0
DEFAULT_HARD_MAX_S = 2400.0
MIN_MOVING_BYTES = 16 * 1024  # 16 KB delta between samples counts as active upload progress
AT_100_REAL_TX_BYTES = 256 * 1024  # 256 KB burst distinguishes real upload data from feed ACKs at 100%
STUCK_100_DONE_S = 60.0  # sticky "Uploading... 100%" with no real TX burst for 60 s = done
STALLED_PROGRESS_S = 180.0  # frozen non-100% progress with zero real app TX for 3 min = stalled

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
    "posting to reels",
    "sharing to reels",
    "sharing your reel",
    "sharing reel",
    "sharing video",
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
    except Exception as exc:  # noqa: BLE001 - unreadable notification service must not abort an upload wait
        from .adb import _is_fatal_adb_guard

        if _is_fatal_adb_guard(exc):
            raise
        return UploadStatus()
    return parse_upload_notifications(dump or "", package, user=user)


_UID_LINE_RE = re.compile(r"package:(\S+)\s+uid:(\d+)")
_USERID_RE = re.compile(r"\buserId=(\d+)")
_KV_UID_TX_RE = re.compile(r"\buid=(\d+)\b.*?\b(?:txBytes|tb)=(\d+)\b")
_APP_UID_ROW_RE = re.compile(r"^\s*(\d+)\s+(\d+)\s+(\d+)\s+(\d+)\s+(\d+)\s*$")
_STATS_MAP_ROW_RE = re.compile(
    r"^\s*\d+\s+(\S+)\s+0x[0-9a-fA-F]+\s+(\d+)\s+\d+\s+(\d+)\s+(\d+)\s+(\d+)\s+(\d+)\b"
)


def _is_wifi_adb(phone) -> bool:
    """True when `phone` talks over Wi-Fi ADB (`host:port` or mDNS), where `wlan0` carries ADB traffic."""
    serial = str(getattr(phone, "serial", "") or "")
    return ":" in serial or "_adb-tls-connect" in serial


def parse_package_uids(raw: str, packages: Iterable[str], user: int = 0) -> dict[str, int]:
    """Parse `pm list packages -U --user <user>` into `{package: effective_uid}`."""
    wanted = {p for p in packages if p}
    if not raw or not wanted:
        return {}
    out: dict[str, int] = {}
    for line in raw.splitlines():
        m = _UID_LINE_RE.search(line)
        if not m:
            continue
        pkg = m.group(1)
        if pkg not in wanted:
            continue
        raw_uid = int(m.group(2))
        out[pkg] = int(user) * 100_000 + (raw_uid % 100_000)
    return out


def resolve_package_uids(
    phone,
    packages: Iterable[str],
    user: int = 0,
    *,
    cache: dict[tuple[int, str], int | None] | None = None,
) -> set[int]:
    """Resolve Android per-user kernel UIDs (`user * 100000 + appId`) for `packages`."""
    pkg_list = [p for p in packages if p]
    if phone is None or not pkg_list:
        return set()
    effective_cache = cache
    if effective_cache is None:
        effective_cache = getattr(phone, "_robotapp_uid_cache", None)
        if effective_cache is None:
            effective_cache = {}
            try:
                setattr(phone, "_robotapp_uid_cache", effective_cache)
            except Exception:  # noqa: BLE001
                pass
    uids: set[int] = set()
    missing: list[str] = []
    for pkg in pkg_list:
        key = (int(user), pkg)
        if key in effective_cache:
            cached = effective_cache[key]
            if cached is not None:
                uids.add(cached)
        else:
            missing.append(pkg)
    if not missing:
        return uids

    try:
        raw = phone.shell(f"pm list packages -U --user {int(user)}", timeout=10) or ""
    except Exception:  # noqa: BLE001
        raw = ""
    if raw:
        for line in raw.splitlines():
            m_all = _UID_LINE_RE.search(line)
            if m_all:
                effective_cache[(int(user), m_all.group(1))] = int(user) * 100_000 + (int(m_all.group(2)) % 100_000)
    parsed = parse_package_uids(raw, missing, user=user)
    still_missing: list[str] = []
    for pkg in missing:
        if pkg in parsed:
            uids.add(parsed[pkg])
            effective_cache[(int(user), pkg)] = parsed[pkg]
        else:
            still_missing.append(pkg)

    for pkg in still_missing:
        try:
            dump = phone.shell(f"dumpsys package {pkg}", timeout=10) or ""
        except Exception:  # noqa: BLE001
            dump = ""
        m = _USERID_RE.search(dump)
        if m:
            eff = int(user) * 100_000 + (int(m.group(1)) % 100_000)
            uids.add(eff)
            effective_cache[(int(user), pkg)] = eff
        elif raw.strip():
            # Only cache miss when `pm list` returned real output so transient shell hiccups retry.
            effective_cache[(int(user), pkg)] = None
    return uids


def parse_trafficcontroller_tx_bytes(dump: str, uids: Iterable[int]) -> int | None:
    """Parse real-time Android 12/13+ eBPF `dumpsys connectivity trafficcontroller` TX bytes for `uids`."""
    want = {int(u) for u in uids}
    if not dump or not want:
        return None

    lines = dump.splitlines()
    # 1. Prefer mAppUidStatsMap (one cumulative row per UID across all non-loopback interfaces; no tag overlap).
    in_app_map = False
    saw_app_rows = False
    matched_app = False
    app_total = 0
    for line in lines:
        stripped = line.strip()
        if "mAppUidStatsMap" in stripped:
            in_app_map = True
            continue
        if in_app_map:
            if not stripped or (stripped.endswith(":") and not stripped[0].isdigit()):
                in_app_map = False
                continue
            m_row = _APP_UID_ROW_RE.match(line)
            if m_row:
                saw_app_rows = True
                uid = int(m_row.group(1))
                if uid in want:
                    app_total += int(m_row.group(4))
                    matched_app = True
                continue
            m_kv = _KV_UID_TX_RE.search(line)
            if m_kv:
                saw_app_rows = True
                uid = int(m_kv.group(1))
                if uid in want:
                    app_total += int(m_kv.group(2))
                    matched_app = True
    if matched_app or saw_app_rows:
        return app_total

    # 2. Fall back to mStatsMapA / mStatsMapB rows (skipping loopback).
    in_stats_map = False
    saw_stats_rows = False
    matched_stats = False
    stats_total = 0
    for line in lines:
        stripped = line.strip()
        if "mStatsMapA" in stripped or "mStatsMapB" in stripped:
            in_stats_map = True
            continue
        if in_stats_map:
            if not stripped or (stripped.endswith(":") and not stripped[0].isdigit()):
                in_stats_map = False
                continue
            m_row = _STATS_MAP_ROW_RE.match(line)
            if m_row:
                saw_stats_rows = True
                iface = m_row.group(1)
                uid = int(m_row.group(2))
                if iface != "lo" and uid in want:
                    stats_total += int(m_row.group(5))
                    matched_stats = True
                continue
            m_kv = _KV_UID_TX_RE.search(line)
            if m_kv:
                saw_stats_rows = True
                uid = int(m_kv.group(1))
                if uid in want:
                    stats_total += int(m_kv.group(2))
                    matched_stats = True
    if matched_stats or saw_stats_rows:
        return stats_total

    # 3. Generic `uid=... txBytes=...` lines anywhere in output.
    gen_total = 0
    gen_matched = False
    for line in lines:
        m_kv = _KV_UID_TX_RE.search(line)
        if m_kv and int(m_kv.group(1)) in want:
            gen_total += int(m_kv.group(2))
            gen_matched = True
    return gen_total if gen_matched else None


def parse_qtaguid_tx_bytes(raw: str, uids: Iterable[int]) -> int | None:
    """Parse `/proc/net/xt_qtaguid/stats` per-UID TX bytes (tag 0x0, non-loopback)."""
    want = {int(u) for u in uids}
    if not raw or not want:
        return None
    saw_row = False
    matched = False
    total = 0
    for line in raw.splitlines():
        cols = line.split()
        if len(cols) < 8 or not cols[0].isdigit():
            continue
        saw_row = True
        iface, tag_hex, uid_s, tx_s = cols[1], cols[2].lower(), cols[3], cols[7]
        if iface == "lo" or tag_hex != "0x0":
            continue
        try:
            uid = int(uid_s)
            tx = int(tx_s)
        except ValueError:
            continue
        if uid in want:
            total += tx
            matched = True
    if matched or saw_row:
        return total
    return None


def parse_tx_bytes(proc_net_dev: str, *, prefer_vpn: bool = False, require_vpn: bool = False) -> int | None:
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
    if prefer_vpn or require_vpn:
        tun_ifaces = sorted(k for k in counters if k.startswith("tun"))
        for name in tun_ifaces:
            if counters[name] >= 0:
                return counters[name]
        if require_vpn:
            return None
    for name in ("wlan0", "wlan1", "eth0", "rmnet0"):
        if name in counters:
            return counters[name]
    return None


def _probe_uid_stat(phone, uids: set[int]) -> int | None:
    ordered = sorted(uids)
    if not ordered:
        return None
    if len(ordered) == 1:
        cmd = f"cat /proc/uid_stat/{ordered[0]}/tcp_snd"
    else:
        joined = " ".join(str(u) for u in ordered)
        cmd = f"for u in {joined}; do cat /proc/uid_stat/$u/tcp_snd 2>/dev/null; done"
    try:
        raw = phone.shell(cmd, timeout=8) or ""
    except Exception:  # noqa: BLE001
        return None
    vals = [int(tok) for tok in raw.split() if tok.isdigit()]
    return sum(vals) if vals else None


def read_app_tx_bytes(
    phone,
    packages: Iterable[str],
    user: int = 0,
    *,
    uid_cache: dict[tuple[int, str], int | None] | None = None,
    source_hint: list[str | None] | None = None,
) -> tuple[int | None, str]:
    """Read real per-app TX bytes for `packages` in `user`, immune to Wi-Fi ADB `wlan0` noise.

    2026-12-10: Over Wi-Fi ADB (`192.168.1.52:5555`), polling traffic sends ~1,620 KB every 5-30 s
    over `wlan0`/`wlan1`, which broke User 0 (G2G) upload tracking and defeated `STUCK_100_DONE_S`.
    Prefer per-UID kernel counters (`dumpsys netstats` BPF `mAppUidStatsMap` on Android 13+,
    `/proc/uid_stat`, `dumpsys connectivity trafficcontroller`, `xt_qtaguid`), then `tun*` in VPN
    spaces, and NEVER trust device-wide `wlan*` over Wi-Fi ADB.
    """
    if phone is None:
        return None, "none"
    pkg_list = [p for p in (packages or ()) if p]
    if pkg_list:
        uids = resolve_package_uids(phone, pkg_list, user=user, cache=uid_cache)
        if uids:
            hint = source_hint[0] if source_hint else None
            order = ["netstats", "uid_stat", "trafficcontroller", "qtaguid"]
            if hint in order:
                order.remove(hint)
                order.insert(0, hint)
            for src in order:
                val: int | None = None
                if src == "netstats":
                    try:
                        raw = phone.shell("dumpsys netstats | sed -n '/mAppUidStatsMap:/,/mStatsMap/p'", timeout=10) or ""
                    except Exception:  # noqa: BLE001
                        raw = ""
                    val = parse_trafficcontroller_tx_bytes(raw, uids)
                elif src == "uid_stat":
                    val = _probe_uid_stat(phone, uids)
                elif src == "trafficcontroller":
                    try:
                        raw = phone.shell("dumpsys connectivity trafficcontroller", timeout=10) or ""
                    except Exception:  # noqa: BLE001
                        raw = ""
                    val = parse_trafficcontroller_tx_bytes(raw, uids)
                elif src == "qtaguid":
                    try:
                        raw = phone.shell("cat /proc/net/xt_qtaguid/stats", timeout=10) or ""
                    except Exception:  # noqa: BLE001
                        raw = ""
                    val = parse_qtaguid_tx_bytes(raw, uids)
                if val is not None:
                    if source_hint is not None:
                        source_hint[0] = src
                    return val, src

    try:
        raw_dev = phone.shell("cat /proc/net/dev", timeout=10) or ""
    except Exception:  # noqa: BLE001
        return None, "none"
    if user != 0:
        tun_val = parse_tx_bytes(raw_dev, prefer_vpn=True, require_vpn=True)
        if tun_val is not None:
            return tun_val, "tun"
    if _is_wifi_adb(phone):
        # Raw `wlan0` over Wi-Fi ADB is dominated by our own polling traffic; refuse to misread it.
        return None, "none"
    val = parse_tx_bytes(raw_dev, prefer_vpn=(user != 0))
    return (val, "wlan") if val is not None else (None, "none")


def read_tx_bytes(phone, user: int = 0, packages: Iterable[str] | None = None) -> int | None:
    """Read current TX byte counter (per-UID app TX when `packages` given, else clean interface TX)."""
    if phone is None:
        return None
    if packages:
        val, _ = read_app_tx_bytes(phone, packages, user=user)
        return val
    try:
        raw = phone.shell("cat /proc/net/dev", timeout=10) or ""
    except Exception:  # noqa: BLE001
        return None
    if user != 0:
        tun_val = parse_tx_bytes(raw, prefer_vpn=True, require_vpn=True)
        if tun_val is not None:
            return tun_val
    if _is_wifi_adb(phone):
        return None
    return parse_tx_bytes(raw, prefer_vpn=(user != 0))


class UploadProgressTracker:
    """Tracks upload notifications, UI upload text, percentage, and per-app TX bytes over time."""

    def __init__(
        self,
        *,
        min_moving_bytes: int = MIN_MOVING_BYTES,
        stuck_100_s: float = STUCK_100_DONE_S,
        stalled_progress_s: float = STALLED_PROGRESS_S,
    ) -> None:
        self.min_moving_bytes = int(min_moving_bytes)
        self.stuck_100_s = max(0.0, float(stuck_100_s))
        self.stalled_progress_s = max(0.0, float(stalled_progress_s))
        self.last_tx: int | None = None
        self._last_tx_source: str = ""
        self.total_tx_delta: int = 0
        self.last_pct: float | None = None
        self.last_moved_at: float | None = None
        self.at_100_since: float | None = None
        self.stalled_since: float | None = None
        self.saw_active: bool = False
        self._uid_cache: dict[tuple[int, str], int | None] = {}
        self._tx_source_hint: list[str | None] = [None]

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
        notif_reader=None,
        tx_reader=None,
    ) -> dict[str, object]:
        t = time.monotonic() if now is None else now
        pkg_list = [p for p in packages if p]

        notif_active = False
        notif_done = False
        notif_pct: float | None = None
        detail = ""

        phone_uid_cache = getattr(phone, "_robotapp_uid_cache", None) if phone is not None else None
        if phone_uid_cache is None and phone is not None:
            phone_uid_cache = self._uid_cache
            try:
                setattr(phone, "_robotapp_uid_cache", phone_uid_cache)
            except Exception:  # noqa: BLE001
                pass
        uid_cache = phone_uid_cache if phone_uid_cache is not None else self._uid_cache

        batched_tx: tuple[int | None, str] | None = None
        if notif_reader is not None:
            for pkg in pkg_list:
                try:
                    st = notif_reader(phone, pkg, user)
                except Exception:  # noqa: BLE001
                    st = UploadStatus()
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
        else:
            # Risk 5: batching `dumpsys notification` + `dumpsys netstats` into ONE shell round-trip is new in the
            # perf stack and never ran after a real Share. It stays OFF by default (`batched_upload_probe`): the
            # two reads are then separate shell calls, as on `main`.
            dump = ""
            use_batch = gates.enabled("batched_upload_probe")
            if phone is not None and pkg_list:
                hint = self._tx_source_hint[0]
                uids = (
                    resolve_package_uids(phone, pkg_list, user=user, cache=uid_cache)
                    if (use_batch and tx_reader is None) else set()
                )
                if use_batch and tx_reader is None and uids and hint in (None, "netstats"):
                    batched = batch_shell(
                        phone,
                        [
                            "dumpsys notification --noredact",
                            "dumpsys netstats | sed -n '/mAppUidStatsMap:/,/mStatsMap/p'",
                        ],
                        timeout=15,
                    )
                    if batched is not None:
                        dump = batched[0]
                        tx_val = parse_trafficcontroller_tx_bytes(batched[1], uids)
                        if tx_val is not None:
                            self._tx_source_hint[0] = "netstats"
                            batched_tx = (tx_val, "netstats")
                if not dump and batched_tx is None:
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

        if tx_reader is not None:
            try:
                tx_now = tx_reader(phone, pkg_list, user)
            except Exception:  # noqa: BLE001
                tx_now = None
            tx_source = "custom" if tx_now is not None else "none"
        elif batched_tx is not None:
            tx_now, tx_source = batched_tx
        else:
            tx_now, tx_source = read_app_tx_bytes(
                phone,
                pkg_list,
                user=user,
                uid_cache=uid_cache,
                source_hint=self._tx_source_hint,
            )

        delta_bytes = 0
        if tx_now is not None:
            if self.last_tx is not None and tx_source == self._last_tx_source and tx_now >= self.last_tx:
                delta_bytes = tx_now - self.last_tx
                self.total_tx_delta += delta_bytes
            self.last_tx = tx_now
            self._last_tx_source = tx_source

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

        # 2026-12-10: detect frozen non-100% uploads (e.g. YouTube stuck at 90% with zero real app TX)
        # so waits and holds exit cleanly after a bounded stall window instead of burning 20+ minutes.
        stalled = False
        if active and not at_100 and not sticky_100_done:
            if moving or self.stalled_since is None:
                self.stalled_since = t
            elif self.stalled_progress_s > 0 and (t - self.stalled_since) >= self.stalled_progress_s:
                stalled = True
                moving = False
        else:
            self.stalled_since = None

        if active:
            self.saw_active = True
        if moving:
            self.last_moved_at = t

        stalled_s = round(t - self.stalled_since, 1) if (active and self.stalled_since is not None) else 0.0
        return {
            "active": active,
            "notif_active": notif_active,
            "done": done,
            "sticky_100_done": sticky_100_done,
            "stalled": stalled,
            "stalled_s": stalled_s,
            "moving": moving,
            "progress_pct": pct,
            "tx_kb_delta": round(delta_bytes / 1024.0, 1),
            "tx_kb_total": round(self.total_tx_delta / 1024.0, 1),
            "tx_source": tx_source,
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

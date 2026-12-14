"""Read S6 recovery_flags.json written by ClipMaker for phone warmup and posting runners."""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .window import default_lock_path

FLAG_FILE_NAME = "recovery_flags.json"


def flag_file_path() -> Path:
    """Path to ``%LOCALAPPDATA%\\PhoneLock\\recovery_flags.json``."""
    return default_lock_path().parent / FLAG_FILE_NAME


def _utc(now: datetime | None = None) -> datetime:
    cur = now or datetime.now(timezone.utc)
    if cur.tzinfo is None:
        return cur.replace(tzinfo=timezone.utc)
    return cur.astimezone(timezone.utc)


def _parse_iso(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
    except (ValueError, TypeError, AttributeError):
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def scale_cap(value: int, factor: float) -> int:
    """Scale an integer write cap by ``factor`` (truncating like ClipMaker safety_caps)."""
    val = int(value)
    fac = float(factor)
    if val <= 0 or fac <= 0.0:
        return 0
    if fac >= 1.0:
        return val
    return int(val * fac)


@dataclass(frozen=True)
class RecoveryFlag:
    """S6 recovery window state for a single profile."""

    reason: str = ""
    writes_blocked_until: datetime | None = None
    uploads_blocked_until: datetime | None = None
    cap_factor: float = 1.0
    cap_factor_until: datetime | None = None
    needs_human: str | None = None

    def writes_blocked(self, now: datetime | None = None) -> bool:
        if self.needs_human:
            return True
        if self.writes_blocked_until is None:
            return False
        return _utc(now) < self.writes_blocked_until

    def uploads_blocked(self, now: datetime | None = None) -> bool:
        if self.needs_human:
            return True
        if self.uploads_blocked_until is None:
            return False
        return _utc(now) < self.uploads_blocked_until

    def factor(self, now: datetime | None = None) -> float:
        if self.writes_blocked(now):
            return 0.0
        if self.cap_factor_until is None or _utc(now) < self.cap_factor_until:
            return min(1.0, max(0.0, float(self.cap_factor)))
        return 1.0

    def upload_block_reason(self, now: datetime | None = None) -> str | None:
        if self.needs_human:
            return self.needs_human
        if self.uploads_blocked_until is not None and _utc(now) < self.uploads_blocked_until:
            why = self.reason or "stop"
            return f"recovery flag blocks uploads ({why}) until {self.uploads_blocked_until.isoformat()}"
        return None

    def write_block_reason(self, now: datetime | None = None) -> str | None:
        if self.needs_human:
            return self.needs_human
        if self.writes_blocked_until is not None and _utc(now) < self.writes_blocked_until:
            why = self.reason or "stop"
            return f"recovery flag blocks writes ({why}) until {self.writes_blocked_until.isoformat()}"
        return None


def read_recovery_flag(profile_id: str | None, path: Path | None = None) -> RecoveryFlag:
    """Read one profile's recovery flag; missing or broken file means no block."""
    pid = str(profile_id or "").strip()
    if not pid:
        return RecoveryFlag()
    try:
        target = Path(path) if path is not None else flag_file_path()
        doc = json.loads(target.read_text(encoding="utf-8"))
        if not isinstance(doc, dict):
            return RecoveryFlag()
        profiles = doc.get("profiles")
        if not isinstance(profiles, dict):
            return RecoveryFlag()
        entry = profiles.get(pid)
    except (OSError, ValueError, TypeError, AttributeError):
        return RecoveryFlag()
    if not isinstance(entry, dict):
        return RecoveryFlag()

    raw_factor = entry.get("cap_factor", 1.0)
    if isinstance(raw_factor, bool) or raw_factor is None:
        factor = 1.0
    else:
        try:
            factor = float(raw_factor)
            if not math.isfinite(factor):
                factor = 1.0
        except (TypeError, ValueError):
            factor = 1.0
    factor = min(1.0, max(0.0, factor))

    nh_raw = entry.get("needs_human")
    needs_human = str(nh_raw).strip() or None if nh_raw else None

    return RecoveryFlag(
        reason=str(entry.get("reason") or ""),
        writes_blocked_until=_parse_iso(entry.get("writes_blocked_until")),
        uploads_blocked_until=_parse_iso(entry.get("uploads_blocked_until")),
        cap_factor=factor,
        cap_factor_until=_parse_iso(entry.get("cap_factor_until")),
        needs_human=needs_human,
    )


def upload_block_reason(
    profile_id: str | None,
    now: datetime | None = None,
    path: Path | None = None,
) -> str | None:
    """Return refusal reason when uploads are blocked by recovery_flags.json, else None."""
    return read_recovery_flag(profile_id, path=path).upload_block_reason(now)

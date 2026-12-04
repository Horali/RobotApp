"""Incident bundles, the unknown-pop-up log, and the read-only `incidents` summary (self-healing §5).

A bundle is one folder per incident: `data/incidents/<YYYY-MM-DD>/<HHMMSS>-<platform>-<step>/` with
`screenshot.png`, `hierarchy.xml` and `incident.json`. The XML comes from the dump the robot already
read (`screen.last_xml`), so a bundle costs no extra screen read.

Nothing here touches the phone: the caller hands in the screen or the phone, and every capture is
best effort. A missing screenshot must never be the reason a post stops.
"""

from __future__ import annotations

import json
import re
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable

from .ui import Element, is_system_nav

WIB = timezone(timedelta(hours=7))
NEW_POPUPS_FILE = "new_popups.jsonl"
DEFAULT_DAYS = 7

# Text that belongs to the system, not to the dialog: a bundle should not be full of clock and battery.
_SYSTEM_TEXT = re.compile(
    r"^(\d{1,2}:\d{2}( ?[ap]m)?|\d{1,3}(\.\d)?|[a-z]{1,3}/s|select|back|home|overview|recents)$", re.I
)


def _safe(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", name).strip("_") or "step"


def _stamp(now: datetime) -> datetime:
    return now.astimezone(WIB) if now.tzinfo else now.replace(tzinfo=WIB)


def _free_dir(base: Path) -> Path:
    """`base`, or `base-2`, `base-3`…: two incidents in one second must not share a folder."""
    target = base
    n = 2
    while target.exists():
        target = base.with_name(f"{base.name}-{n}")
        n += 1
    return target


def _screenshot(bundle: Path, screen: Any, phone: Any) -> None:
    path = bundle / "screenshot.png"
    for take in (lambda: screen.screenshot(path), lambda: phone.screencap(path)):
        try:
            take()
        except (AttributeError, OSError, RuntimeError, ValueError):
            continue
        if path.exists() and path.stat().st_size:
            return


def _hierarchy(bundle: Path, screen: Any, xml: str | None) -> None:
    if xml is None:
        xml = getattr(screen, "last_xml", "") or ""
        if not xml:
            try:
                xml = screen.dump_xml()
            except (AttributeError, OSError, RuntimeError, ValueError):
                xml = ""
    (bundle / "hierarchy.xml").write_text(xml, encoding="utf-8")


def save_incident(incidents_dir: Path, *, platform: str, step: str, phase: str = "", job_id: str = "",
                  upload_id: str = "", brand: str = "", user: int | None = None, expected_screen: str = "",
                  trigger: str = "", attempts: Iterable[dict[str, Any]] | None = None, result: str = "",
                  reason: str = "", screen: Any = None, phone: Any = None, xml: str | None = None,
                  now: datetime | None = None) -> Path:
    """Write one incident bundle and return its folder."""
    moment = _stamp(now or datetime.now(timezone.utc))
    bundle = _free_dir(Path(incidents_dir) / moment.strftime("%Y-%m-%d") / f"{moment:%H%M%S}-{_safe(platform)}-{_safe(step)}")
    bundle.mkdir(parents=True, exist_ok=True)
    if screen is not None or phone is not None:
        _screenshot(bundle, screen, phone)
    _hierarchy(bundle, screen, xml)
    body: dict[str, Any] = {
        "ts": moment.isoformat(),
        "job_id": job_id,
        "upload_id": upload_id,
        "brand": brand,
        "user": user,
        "platform": platform,
        "step": step,
        "phase": phase,
        "expected_screen": expected_screen,
        "trigger": trigger,
        "attempts": list(attempts or []),
        "result": result,
        "reason": reason,
    }
    (bundle / "incident.json").write_text(json.dumps(body, ensure_ascii=False, indent=2), encoding="utf-8")
    return bundle


def _texts(elements: Iterable[Element]) -> tuple[list[str], list[str]]:
    """(the dialog's texts, its buttons), without system chrome, in screen order and without repeats."""
    texts: list[str] = []
    buttons: list[str] = []
    for e in elements:
        if is_system_nav(e) or e.resource_id.startswith("com.android.systemui:"):
            continue
        for label in (e.text, e.desc):
            label = (label or "").strip()
            if not label or _SYSTEM_TEXT.match(label):
                continue
            bucket = buttons if e.clickable else texts
            if label not in bucket:
                bucket.append(label)
    return texts, buttons


def log_unknown_popup(incidents_dir: Path, *, platform: str, step: str, incident_dir: Path | str,
                      elements: Iterable[Element], action: str, worked: bool,
                      now: datetime | None = None) -> dict[str, Any]:
    """Append one Stage 2b dismissal to `new_popups.jsonl`, so a real pop-up can become a rule."""
    texts, buttons = _texts(elements)
    record: dict[str, Any] = {
        "ts": _stamp(now or datetime.now(timezone.utc)).isoformat(),
        "platform": platform,
        "step": step,
        "incident_dir": str(incident_dir).replace("\\", "/"),
        "texts": texts,
        "buttons": buttons,
        "action": action,
        "worked": bool(worked),
    }
    directory = Path(incidents_dir)
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / NEW_POPUPS_FILE).open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, ensure_ascii=False) + "\n")
    return record


def _since(since: date | None, today: date | None) -> date:
    return since or (today or datetime.now(WIB).date()) - timedelta(days=DEFAULT_DAYS)


def _day_of(stamp: str) -> date | None:
    try:
        return datetime.fromisoformat(stamp).date()
    except (TypeError, ValueError):
        return None


def load_incidents(incidents_dir: Path, *, since: date | None = None, platform: str | None = None,
                   today: date | None = None) -> list[dict[str, Any]]:
    """Every `incident.json` from `since` on, oldest first, with its folder added as `dir`."""
    start = _since(since, today)
    out: list[dict[str, Any]] = []
    for path in sorted(Path(incidents_dir).glob("*/**/incident.json")):
        try:
            body = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        day = _day_of(str(body.get("ts", ""))) or _day_of(path.parent.parent.name)
        if day is None or day < start:
            continue
        if platform and body.get("platform") != platform:
            continue
        body["dir"] = str(path.parent).replace("\\", "/")
        out.append(body)
    out.sort(key=lambda b: str(b.get("ts", "")))
    return out


def load_new_popups(incidents_dir: Path, *, since: date | None = None, platform: str | None = None,
                    today: date | None = None) -> list[dict[str, Any]]:
    """Every `new_popups.jsonl` line from `since` on, oldest first."""
    start = _since(since, today)
    path = Path(incidents_dir) / NEW_POPUPS_FILE
    out: list[dict[str, Any]] = []
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return out
    for line in lines:
        try:
            body = json.loads(line)
        except ValueError:
            continue
        day = _day_of(str(body.get("ts", "")))
        if day is None or day < start:
            continue
        if platform and body.get("platform") != platform:
            continue
        out.append(body)
    out.sort(key=lambda b: str(b.get("ts", "")))
    return out


def summarize_incidents(incidents_dir: Path, *, since: date | None = None, platform: str | None = None,
                        today: date | None = None) -> dict[str, Any]:
    """Counts by platform/step/result, the bundles themselves, and the unknown pop-ups still unpromoted."""
    start = _since(since, today)
    bundles = load_incidents(incidents_dir, since=start, platform=platform)
    popups = load_new_popups(incidents_dir, since=start, platform=platform)
    counts: dict[str, dict[str, int]] = {}
    for body in bundles:
        key = f"{body.get('platform') or '?'}/{body.get('step') or '?'}/{body.get('result') or '?'}"
        counts.setdefault(key, {"count": 0, "recovered": 0, "failed": 0})
        counts[key]["count"] += 1
        if body.get("result") == "recovered":
            counts[key]["recovered"] += 1
        elif body.get("result"):
            counts[key]["failed"] += 1
    return {
        "since": start.isoformat(),
        "platform": platform,
        "incidents": len(bundles),
        "counts": dict(sorted(counts.items())),
        "bundles": [{"ts": b.get("ts"), "platform": b.get("platform"), "step": b.get("step"),
                     "result": b.get("result"), "dir": b.get("dir")} for b in bundles],
        "new_popups": len(popups),
        "unpromoted": popups,
    }


def format_incidents_table(summary: dict[str, Any]) -> str:
    """The human summary: counts first, then each bundle, then the unknown pop-ups to turn into rules."""
    lines = [f"incidents since {summary.get('since')}"
             + (f" (platform {summary['platform']})" if summary.get("platform") else "")
             + f": {summary.get('incidents', 0)}"]
    counts = summary.get("counts") or {}
    if not counts:
        lines.append("  (none)")
    for key, c in counts.items():
        lines.append(f"  {key}: {c['count']} (recovered {c['recovered']}, failed {c['failed']})")
    for b in summary.get("bundles") or []:
        lines.append(f"  {b.get('ts')} {b.get('platform')}/{b.get('step')} {b.get('result')}: {b.get('dir')}")
    popups = summary.get("unpromoted") or []
    lines.append(f"unknown pop-ups logged: {summary.get('new_popups', 0)}")
    for p in popups:
        worked = "worked" if p.get("worked") else "did NOT work"
        lines.append(f"  {p.get('ts')} {p.get('platform')}/{p.get('step')} {p.get('action')} ({worked}): "
                     f"{', '.join((p.get('buttons') or [])[:6])}")
    return "\n".join(lines)

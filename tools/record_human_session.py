"""One-command 5-minute real human touch recorder & evaluator on Infinix X6815D.

Acquires PhoneLock cleanly, installs/launches MotionProbe in interactive Human Feed Mode
(vertical social-feed cards + Like/Save/Comment buttons + 5:00 timer + accelerometer/gyro),
waits until the user finishes (taps DONE or timer hits 00:00), pulls the real human JSONL,
reports hardware & kinematic stats, and optionally evaluates live `/dev/uinput` strokes directly
against the user's own real Infinix X6815D thumb traces.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from robotapp.config import Settings
from robotapp.touch_model import from_live_motion_probe
from robotapp.window import LockHeld, PhoneLock

PROBE_PKG = "com.robotapp.motionprobe"
PROBE_ACTIVITY = f"{PROBE_PKG}/.MotionProbeActivity"
PROBE_REMOTE_JSONL = f"/sdcard/Android/data/{PROBE_PKG}/files/events.jsonl"
DEFAULT_OUT = REPO_ROOT / "data" / "detect" / "human_infinix_5min.jsonl"


def _adb(adb: Path, serial: str | None, *args: str, timeout: float = 30.0) -> subprocess.CompletedProcess[str]:
    cmd = [str(adb)]
    if serial:
        cmd.extend(["-s", serial])
    cmd.extend(args)
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=False)


def find_infinix_serial(adb: Path, preferred: str | None = None) -> str:
    from tools.verify_live_input import find_infinix_serial as _find
    return _find(adb, preferred=preferred)


def summarize_human_jsonl(path: Path) -> dict[str, Any]:
    strokes = from_live_motion_probe(path, return_metadata=True)
    sensors = {"accel": 0, "gyro": 0}
    session_end: dict[str, Any] | None = None
    hud_events = 0
    with path.open("r", encoding="utf-8", errors="replace") as fh:
        for raw in fh:
            raw = raw.strip()
            if not raw:
                continue
            try:
                rec = json.loads(raw)
            except json.JSONDecodeError:
                continue
            t = rec.get("type")
            if t == "sensor":
                sk = str(rec.get("sensor", ""))
                if sk in sensors:
                    sensors[sk] += 1
            elif t == "session_end":
                session_end = rec
            elif t == "motion" and rec.get("hudTouch"):
                hud_events += 1

    swipes = []
    taps = []
    pressures: list[float] = []
    sizes: list[float] = []
    tmaj: list[float] = []
    tmin: list[float] = []
    dev_names: set[str] = set()
    dev_ids: set[int] = set()
    for st, meta in strokes:
        pts = st.samples
        if not pts:
            continue
        dx = pts[-1].x - pts[0].x
        dy = pts[-1].y - pts[0].y
        dist = (dx * dx + dy * dy) ** 0.5
        if dist >= 80.0 and len(pts) >= 5:
            swipes.append(st)
        else:
            taps.append(st)
        for s in pts:
            pressures.append(s.pressure)
            sizes.append(s.size)
            tmaj.append(s.touch_major)
            tmin.append(s.touch_minor)
        if meta.get("device_name"):
            dev_names.add(str(meta["device_name"]))
        if meta.get("device_id") is not None:
            dev_ids.add(int(meta["device_id"]))

    return {
        "file": str(path),
        "totalStrokes": len(strokes),
        "validSwipes": len(swipes),
        "taps": len(taps),
        "hudEventsIgnored": hud_events,
        "sensorSamples": sensors,
        "deviceIds": sorted(dev_ids),
        "deviceNames": sorted(dev_names),
        "pressureRange": [round(min(pressures), 4), round(max(pressures), 4)] if pressures else None,
        "sizeRange": [round(min(sizes), 4), round(max(sizes), 4)] if sizes else None,
        "touchMajorRangePx": [round(min(tmaj), 2), round(max(tmaj), 2)] if tmaj else None,
        "touchMinorRangePx": [round(min(tmin), 2), round(max(tmin), 2)] if tmin else None,
        "sessionEnd": session_end,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="Record a real human touch session on Infinix X6815D.")
    ap.add_argument("--serial", default=None, help="Explicit Infinix X6815D serial")
    ap.add_argument("--duration", type=int, default=300, help="Recording duration in seconds (default 300 = 5 min)")
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT, help="Destination JSONL path")
    ap.add_argument("--uninstall-after", action="store_true", help="Uninstall MotionProbe after pulling data")
    ap.add_argument("--pull-only", action="store_true", help="Only pull & summarize an already-recorded session")
    args = ap.parse_args()

    os.environ["ROBOTAPP_BUILD_MODE"] = "1"
    adb = Settings.load().adb
    serial = find_infinix_serial(adb, preferred=args.serial)

    lock = PhoneLock(holder="human-touch-record")
    try:
        lock.acquire(wait_s=30.0)
    except LockHeld as exc:
        print(f"ERROR: PhoneLock is currently held ({exc}); refusing to steal lock.", file=sys.stderr)
        return 2

    try:
        if not args.pull_only:
            apk = REPO_ROOT / "tools" / "uhid_touch" / "MotionProbe.apk"
            if not apk.exists():
                print(f"ERROR: Missing {apk}; run tools/uhid_touch/build.ps1 first.", file=sys.stderr)
                return 1
            inst = _adb(adb, serial, "install", "-r", str(apk), timeout=45.0)
            if inst.returncode != 0:
                print(f"ERROR: adb install failed: {inst.stderr.strip()}", file=sys.stderr)
                return 1
            _adb(adb, serial, "shell", "input", "keyevent", "KEYCODE_WAKEUP")
            _adb(adb, serial, "shell", "wm", "dismiss-keyguard")
            _adb(adb, serial, "shell", "am", "force-stop", PROBE_PKG)
            time.sleep(0.3)
            _adb(
                adb, serial, "shell", "am", "start", "-n", PROBE_ACTIVITY,
                "--ez", "feed_mode", "true",
                "--ez", "clear", "true",
                "--ei", "duration_sec", str(args.duration),
            )
            print(f"MotionProbe Feed Mode is now LIVE on Infinix ({serial}) for {args.duration}s.")
            print("Scroll, flick, read, and tap naturally. Tap DONE on the phone when finished (or wait for 00:00).")

            deadline = time.time() + args.duration + 90.0
            while time.time() < deadline:
                time.sleep(3.0)
                chk = _adb(adb, serial, "shell", f"grep -q '\"session_end\"' {PROBE_REMOTE_JSONL} && echo DONE || echo REC")
                if "DONE" in chk.stdout:
                    print("Detected session_end on phone!")
                    break

        args.out.parent.mkdir(parents=True, exist_ok=True)
        pull = _adb(adb, serial, "pull", PROBE_REMOTE_JSONL, str(args.out), timeout=45.0)
        if pull.returncode != 0:
            print(f"ERROR: adb pull failed: {pull.stderr.strip()}", file=sys.stderr)
            return 1

        _adb(adb, serial, "shell", "am", "force-stop", PROBE_PKG)
        _adb(adb, serial, "shell", "input", "keyevent", "KEYCODE_HOME")
        if args.uninstall_after:
            _adb(adb, serial, "uninstall", PROBE_PKG)

        summary = summarize_human_jsonl(args.out)
        print(json.dumps(summary, indent=2))
        return 0
    finally:
        lock.release()


if __name__ == "__main__":
    raise SystemExit(main())

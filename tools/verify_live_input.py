"""Live Infinix X6815D verification for `/dev/uhid` input fidelity, U2Screen detach, and morning-run health.

Runs strictly under `PhoneLock`, targets only `Infinix_X6815D` (never `SM_S936B`),
stays on User 0, and never touches any social app account or Post button.
"""

from __future__ import annotations

import argparse
import json
import os
import random
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from robotapp.config import Settings
from robotapp.input_driver import InputDriver
from robotapp.touch_model import TouchSynthesizer
from robotapp.ui import U2Screen
from robotapp.window import LockHeld, PhoneLock, WindowGuard

PROBE_PKG = "com.robotapp.motionprobe"
PROBE_ACTIVITY = f"{PROBE_PKG}/.MotionProbeActivity"
PROBE_REMOTE_JSONL = f"/sdcard/Android/data/{PROBE_PKG}/files/events.jsonl"
DEFAULT_OUT_JSONL = REPO_ROOT / "data" / "detect" / "live_uhid_eval.jsonl"
DEFAULT_TAPS_JSONL = REPO_ROOT / "data" / "detect" / "live_taps_eval.jsonl"
DEFAULT_DETACH_JSONL = REPO_ROOT / "data" / "detect" / "live_detach_eval.jsonl"
DEFAULT_REPORT = REPO_ROOT / "data" / "detect" / "live_verify_report.json"


def _adb(adb: Path, serial: str | None, *args: str, timeout: float = 30.0) -> subprocess.CompletedProcess[str]:
    cmd = [str(adb)]
    if serial:
        cmd.extend(["-s", serial])
    cmd.extend(args)
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=False)


def find_infinix_serial(adb: Path, preferred: str | None = None) -> str:
    res = _adb(adb, None, "devices", "-l", timeout=15.0)
    if res.returncode != 0:
        raise RuntimeError(f"adb devices failed: {res.stderr.strip()}")
    candidates: list[str] = []
    for line in res.stdout.splitlines():
        line = line.strip()
        if not line or line.startswith("List of"):
            continue
        parts = line.split()
        if len(parts) < 2 or parts[1] != "device":
            continue
        ser = parts[0]
        if "Infinix_X6815D" in line or "X6815D" in line:
            candidates.append(ser)
    if preferred and preferred in candidates:
        return preferred
    if not candidates:
        raise RuntimeError(f"Infinix_X6815D not found in adb devices:\n{res.stdout}")
    # Prefer numeric IP:port over mDNS if both are listed (more stable on Windows adb).
    for c in candidates:
        if re.match(r"^\d+\.\d+\.\d+\.\d+:\d+$", c):
            return c
    return candidates[0]


def ensure_awake(adb: Path, serial: str) -> None:
    _adb(adb, serial, "shell", "input", "keyevent", "KEYCODE_WAKEUP")
    time.sleep(0.3)
    _adb(adb, serial, "shell", "wm", "dismiss-keyguard")
    time.sleep(0.3)


def summarize_probe_jsonl(path: Path) -> dict[str, Any]:
    snapshots = 0
    motions: list[dict[str, Any]] = []
    with path.open("r", encoding="utf-8", errors="replace") as fh:
        for raw in fh:
            raw = raw.strip()
            if not raw:
                continue
            try:
                rec = json.loads(raw)
            except json.JSONDecodeError:
                continue
            if rec.get("type") == "snapshot":
                snapshots += 1
            elif rec.get("type") == "motion" and rec.get("channel") == "touch":
                motions.append(rec)

    actions: dict[str, int] = {}
    device_ids: set[int] = set()
    sources: set[str] = set()
    tool_types: set[str] = set()
    flags: set[int] = set()
    is_virtual: set[bool] = set()
    is_external: set[bool] = set()
    dev_names: set[str] = set()
    verified_vals: set[bool] = set()
    verified_dev_ids: set[int] = set()
    a11y_enabled: set[bool] = set()
    pressures: list[float] = []
    sizes: list[float] = []
    hist_sizes: list[int] = []
    subpix_moves = 0
    total_moves = 0

    for m in motions:
        act = str(m.get("actionName", m.get("action")))
        actions[act] = actions.get(act, 0) + 1
        if "deviceId" in m:
            device_ids.add(int(m["deviceId"]))
        if "sourceHex" in m:
            sources.add(str(m["sourceHex"]))
        if "toolTypeName" in m:
            tool_types.add(str(m["toolTypeName"]))
        if "flags" in m:
            flags.add(int(m["flags"]))
        if "pressure" in m:
            pressures.append(float(m["pressure"]))
        if "size" in m:
            sizes.append(float(m["size"]))
        if "historySize" in m:
            hist_sizes.append(int(m["historySize"]))
        if act == "ACTION_MOVE":
            total_moves += 1
            x = float(m.get("x", 0.0))
            y = float(m.get("y", 0.0))
            if abs(x - round(x)) > 1e-3 or abs(y - round(y)) > 1e-3:
                subpix_moves += 1
        dev = m.get("inputDevice")
        if isinstance(dev, dict):
            if "isVirtual" in dev:
                is_virtual.add(bool(dev["isVirtual"]))
            if "isExternal" in dev:
                is_external.add(bool(dev["isExternal"]))
            if "name" in dev:
                dev_names.add(str(dev["name"]))
        ver = m.get("verification")
        if isinstance(ver, dict):
            if ver.get("verified") is not None:
                verified_vals.add(bool(ver["verified"]))
            if ver.get("verifiedDeviceId") is not None:
                verified_dev_ids.add(int(ver["verifiedDeviceId"]))
        acc = m.get("accessibility")
        if isinstance(acc, dict) and "isEnabled" in acc:
            a11y_enabled.add(bool(acc["isEnabled"]))

    return {
        "file": str(path),
        "snapshots": snapshots,
        "motionEvents": len(motions),
        "actions": actions,
        "deviceIds": sorted(device_ids),
        "isVirtual": sorted(is_virtual),
        "isExternal": sorted(is_external),
        "deviceNames": sorted(dev_names),
        "sources": sorted(sources),
        "toolTypes": sorted(tool_types),
        "flags": sorted(flags),
        "verified": sorted(verified_vals),
        "verifiedDeviceIds": sorted(verified_dev_ids),
        "accessibilityEnabled": sorted(a11y_enabled),
        "pressure": {
            "min": round(min(pressures), 4) if pressures else None,
            "max": round(max(pressures), 4) if pressures else None,
            "unique": len({round(p, 4) for p in pressures}),
        },
        "size": {
            "min": round(min(sizes), 4) if sizes else None,
            "max": round(max(sizes), 4) if sizes else None,
            "unique": len({round(s, 4) for s in sizes}),
        },
        "historySizeMax": max(hist_sizes) if hist_sizes else 0,
        "historyBatchedMoves": sum(1 for h in hist_sizes if h > 0),
        "subpixelMoveFraction": round(subpix_moves / max(1, total_moves), 4),
    }


def check_a11y_state(adb: Path, serial: str) -> dict[str, Any]:
    s_en = _adb(adb, serial, "shell", "settings", "get", "secure", "accessibility_enabled").stdout.strip()
    dump = _adb(adb, serial, "shell", "dumpsys", "accessibility").stdout
    bound = re.findall(r"Bound services:\s*\{[^}]*\}", dump)
    enabled = re.findall(r"Enabled services:\s*\{[^}]*\}", dump)
    u2_running = "uiautomator" in dump.lower()
    return {
        "accessibility_enabled": s_en,
        "bound_services": bound[:4],
        "enabled_services": enabled[:4],
        "uiautomator_in_dumpsys": u2_running,
    }


def _is_safe_for_android_edges(stroke: Any) -> bool:
    """Keep stroke start away from Android top status bar and bottom gesture pill."""
    if not stroke.samples or len(stroke.samples) < 5:
        return False
    s0 = stroke.samples[0]
    if not (25.0 <= s0.x <= 1055.0 and 110.0 <= s0.y <= 2360.0):
        return False
    dur_ms = stroke.samples[-1].t_ms - stroke.samples[0].t_ms
    return 40.0 <= dur_ms <= 2450.0


def run_uhid_capture(
    adb: Path,
    serial: str,
    guard: WindowGuard,
    out_jsonl: Path,
    taps_jsonl: Path,
    n_swipes: int = 150,
    n_taps: int = 20,
    seed: int = 20261207,
    uhid_mode: str = "uinput",
    install_probe: bool = False,
    dataset: str = "combined",
) -> dict[str, Any]:
    ensure_awake(adb, serial)
    if install_probe:
        apk = REPO_ROOT / "tools" / "uhid_touch" / "MotionProbe.apk"
        if apk.exists():
            _adb(adb, serial, "install", "-r", str(apk), timeout=45.0)

    rng = random.Random(seed)
    hw_prof = "infinix_mtk" if (dataset == "infinix_x6815d" or uhid_mode == "uinput") else "generic"
    synth = TouchSynthesizer(seed=seed, hardware_profile=hw_prof)

    selected_strokes: list[tuple[str, str, Any]] = []
    if dataset == "infinix_x6815d":
        per_blk = 9
        n_blks = max(2, round(n_swipes / per_blk))
        raw_items = synth.synthesize_for_eval("infinix_x6815d", n_users=n_blks, strokes_per_user=per_blk, seed=seed)
        selected_strokes = list(raw_items[:n_swipes])
    else:
        # Match the exact natural held-out human evaluation proportion (~67% BioIdent, ~33% Touchalytics)
        # in user-grouped blocks of 10 swipes per persona.
        per_user = 10
        total_users = max(3, round(n_swipes / per_user))
        n_bio_users = max(2, round(total_users * 0.67))
        n_ta_users = max(1, total_users - n_bio_users)
        for ds_idx, (ds_name, n_u) in enumerate((("bioident", n_bio_users), ("touchalytics", n_ta_users))):
            raw_items = synth.synthesize_for_eval(
                ds_name, n_users=n_u, strokes_per_user=per_user * 3, seed=seed + ds_idx * 97
            )
            by_user: dict[str, list[tuple[str, str, Any]]] = {}
            for uid, sid, stroke in raw_items:
                if not _is_safe_for_android_edges(stroke):
                    continue
                bucket = by_user.setdefault(uid, [])
                if len(bucket) < per_user:
                    bucket.append((uid, sid, stroke))
            for uid in sorted(by_user):
                selected_strokes.extend(by_user[uid])

    sent_path = out_jsonl.with_name(out_jsonl.stem + "_sent.jsonl")
    sent_path.parent.mkdir(parents=True, exist_ok=True)
    with sent_path.open("w", encoding="utf-8") as sf:
        for uid, sid, st in selected_strokes:
            rec = {
                "uid": uid,
                "sid": sid,
                "direction": st.direction,
                "samples": [
                    {"t_ms": s.t_ms, "x": s.x, "y": s.y, "p": s.pressure, "s": s.size}
                    for s in st.samples
                ],
            }
            sf.write(json.dumps(rec) + "\n")

    uhid_name = "mtk-tpd" if uhid_mode == "uinput" else "qwerty2"
    driver = InputDriver(
        adb, serial, guard=guard, synthesizer=synth, backend="uhid",
        uhid_mode=uhid_mode, uhid_name=uhid_name,
    )
    try:
        # Open persistent /dev/uinput BEFORE launching the target app so InputDeviceListener
        # never observes a mid-session onInputDeviceAdded() hot-plug inside the foreground app.
        driver.start()
        _adb(adb, serial, "shell", "am", "force-stop", PROBE_PKG)
        time.sleep(0.3)
        _adb(adb, serial, "shell", "am", "start", "-n", PROBE_ACTIVITY, "--ez", "clear", "true")
        time.sleep(1.2)
        for _uid, _sid, stroke in selected_strokes:
            driver.execute_stroke(stroke)
            time.sleep(rng.uniform(0.08, 0.16))
        time.sleep(0.5)

        out_jsonl.parent.mkdir(parents=True, exist_ok=True)
        pull = _adb(adb, serial, "pull", PROBE_REMOTE_JSONL, str(out_jsonl), timeout=30.0)
        if pull.returncode != 0:
            raise RuntimeError(f"adb pull swipes failed: {pull.stderr.strip()}")

        # Separate clean tap capture so taps stay isolated from the swipe eval JSONL.
        if n_taps > 0:
            _adb(adb, serial, "shell", "am", "start", "-n", PROBE_ACTIVITY, "--ez", "clear", "true")
            time.sleep(0.8)
            for _ in range(n_taps):
                tx = rng.uniform(240.0, 840.0)
                ty = rng.uniform(520.0, 1850.0)
                driver.tap(tx, ty)
                time.sleep(rng.uniform(0.08, 0.16))
            time.sleep(0.4)
    finally:
        driver.close()

    time.sleep(0.4)
    di = _adb(adb, serial, "shell", "dumpsys", "input").stdout
    mtk_dev_blocks = len(re.findall(r"^\s*Device\s+\d+:\s+mtk-tpd\s*$", di, flags=re.MULTILINE))
    uhid_still_present = ("Name: qwerty2" in di) or ("uhid-touch/" in di) or (mtk_dev_blocks > 1)

    taps_summary: dict[str, Any] = {}
    if n_taps > 0:
        taps_jsonl.parent.mkdir(parents=True, exist_ok=True)
        pull_taps = _adb(adb, serial, "pull", PROBE_REMOTE_JSONL, str(taps_jsonl), timeout=30.0)
        if pull_taps.returncode != 0:
            raise RuntimeError(f"adb pull taps failed: {pull_taps.stderr.strip()}")
        taps_summary = summarize_probe_jsonl(taps_jsonl)

    summary = summarize_probe_jsonl(out_jsonl)
    summary["sentSwipes"] = len(selected_strokes)
    summary["uhidMode"] = uhid_mode
    summary["sentJsonl"] = str(sent_path)
    summary["uhidPresentAfterClose"] = uhid_still_present
    summary["tapsSummary"] = taps_summary
    return summary


def run_detach_verification(
    adb: Path,
    serial: str,
    guard: WindowGuard,
    out_jsonl: Path,
) -> dict[str, Any]:
    ensure_awake(adb, serial)
    _adb(adb, serial, "shell", "am", "force-stop", PROBE_PKG)
    time.sleep(0.3)
    _adb(adb, serial, "shell", "am", "start", "-n", PROBE_ACTIVITY, "--ez", "clear", "true")
    time.sleep(1.0)

    driver = InputDriver(adb, serial, guard=guard, backend="uhid")
    screen = U2Screen.connect(serial, guard=guard, input_driver=driver)
    try:
        # 1. Attach uiautomator2 via a hierarchy/window-size read.
        sz = screen.size()
        attached_state = check_a11y_state(adb, serial)

        # 2. Detach uiautomator2 while keeping cached size and InputDriver ready.
        screen.detach()
        time.sleep(1.2)
        detached_before_touch = check_a11y_state(adb, serial)

        # 3. Clear probe log and send real touches through screen while detached!
        _adb(adb, serial, "shell", "am", "start", "-n", PROBE_ACTIVITY, "--ez", "clear", "true")
        time.sleep(0.8)
        screen.swipe_up()
        time.sleep(0.25)
        screen.tap_xy(540, 1200)
        time.sleep(0.4)
        detached_after_touch = check_a11y_state(adb, serial)
    finally:
        screen.close()

    time.sleep(0.4)
    out_jsonl.parent.mkdir(parents=True, exist_ok=True)
    _adb(adb, serial, "pull", PROBE_REMOTE_JSONL, str(out_jsonl), timeout=30.0)
    probe_summary = summarize_probe_jsonl(out_jsonl)
    return {
        "screenSize": list(sz),
        "whileAttached": attached_state,
        "afterDetachBeforeTouch": detached_before_touch,
        "afterDetachAfterTouch": detached_after_touch,
        "probeDuringDetachedTouch": probe_summary,
    }


def run_os_health_check(adb: Path, serial: str) -> dict[str, Any]:
    def g(*args: str) -> str:
        return _adb(adb, serial, "shell", *args).stdout.strip()

    users_out = g("pm", "list", "users")
    batt_out = g("dumpsys", "battery")
    level_m = re.search(r"level:\s*(\d+)", batt_out)
    temp_m = re.search(r"temperature:\s*(\d+)", batt_out)

    # Also run `robot --json doctor` in a subprocess with PHONE_SERIAL and ROBOTAPP_BUILD_MODE=1.
    env = os.environ.copy()
    env["ROBOTAPP_BUILD_MODE"] = "1"
    env["PHONE_SERIAL"] = serial
    env["PYTHONPATH"] = f"{REPO_ROOT}{os.pathsep}{REPO_ROOT / '.venv' / 'Lib' / 'site-packages'}"
    doc_proc = subprocess.run(
        [sys.executable, "-m", "robotapp.cli", "--json", "doctor"],
        capture_output=True,
        text=True,
        timeout=45,
        env=env,
        check=False,
    )
    doctor_json: Any = None
    if doc_proc.stdout.strip():
        try:
            doctor_json = json.loads(doc_proc.stdout)
        except json.JSONDecodeError:
            doctor_json = {"raw": doc_proc.stdout.strip()[:1000]}

    return {
        "current_user": g("am", "get-current-user"),
        "timezone": g("getprop", "persist.sys.timezone"),
        "debug_app": g("settings", "get", "global", "debug_app"),
        "ro_test_harness": g("getprop", "ro.test_harness"),
        "default_ime": g("settings", "get", "secure", "default_input_method"),
        "accessibility_enabled": g("settings", "get", "secure", "accessibility_enabled"),
        "users": [ln.strip() for ln in users_out.splitlines() if "UserInfo{" in ln],
        "battery_level": int(level_m.group(1)) if level_m else None,
        "battery_temp_c": round(int(temp_m.group(1)) / 10.0, 1) if temp_m else None,
        "doctor_returncode": doc_proc.returncode,
        "doctor_json": doctor_json,
        "doctor_stderr": doc_proc.stderr.strip()[:500],
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="Live phone UHID + detach + health verification.")
    ap.add_argument("--serial", default=None, help="Explicit Infinix X6815D serial")
    ap.add_argument("--swipes", type=int, default=150)
    ap.add_argument("--taps", type=int, default=20)
    ap.add_argument("--mode", default="uinput", choices=("uinput", "toolwidth", "default"))
    ap.add_argument("--dataset", default="combined", choices=("combined", "infinix_x6815d"))
    ap.add_argument("--install-probe", action="store_true")
    ap.add_argument("--out-jsonl", type=Path, default=DEFAULT_OUT_JSONL)
    ap.add_argument("--taps-jsonl", type=Path, default=DEFAULT_TAPS_JSONL)
    ap.add_argument("--detach-jsonl", type=Path, default=DEFAULT_DETACH_JSONL)
    ap.add_argument("--report", type=Path, default=DEFAULT_REPORT)
    ap.add_argument("--skip-capture", action="store_true")
    ap.add_argument("--skip-detach", action="store_true")
    ap.add_argument("--skip-health", action="store_true")
    ap.add_argument("--uninstall-probe", action="store_true")
    args = ap.parse_args()

    os.environ["ROBOTAPP_BUILD_MODE"] = "1"
    settings = Settings.load()
    adb = settings.adb
    serial = find_infinix_serial(adb, preferred=args.serial)

    lock = PhoneLock(holder="neon-live-verify")
    try:
        lock.acquire(wait_s=30.0)
    except LockHeld as exc:
        print(f"ERROR: PhoneLock is currently held ({exc}); refusing to steal lock.", file=sys.stderr)
        return 2

    report: dict[str, Any] = {
        "serial": serial,
        "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    try:
        guard = WindowGuard()
        if not args.skip_capture:
            report["uhidCapture"] = run_uhid_capture(
                adb, serial, guard, args.out_jsonl, args.taps_jsonl,
                n_swipes=args.swipes, n_taps=args.taps,
                uhid_mode=args.mode, install_probe=args.install_probe, dataset=args.dataset,
            )
        if not args.skip_detach:
            report["detachVerification"] = run_detach_verification(
                adb, serial, guard, args.detach_jsonl
            )

        _adb(adb, serial, "shell", "am", "force-stop", PROBE_PKG)
        _adb(adb, serial, "shell", "input", "keyevent", "KEYCODE_HOME")
        if args.uninstall_probe:
            un = _adb(adb, serial, "uninstall", PROBE_PKG)
            report["probeUninstalled"] = (un.returncode == 0, un.stdout.strip())

        if not args.skip_health:
            report["osHealth"] = run_os_health_check(adb, serial)
    finally:
        released = lock.release()
        report["lockReleased"] = released

    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

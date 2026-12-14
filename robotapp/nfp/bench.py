"""[NFP] Live bench: N dry-run sittings on the REAL phone for the vtubers test brand (space 11).

    python -m robotapp.nfp.bench --template <sitting.json> --n 30          # run
    python -m robotapp.nfp.bench --summary data/nfp/bench-<stamp>.jsonl    # read a past run

Each sitting is `python -m robotapp.cli sitting --file x.json --dry-run` with ROBOTAPP_BUILD_MODE=1: the sitting
command brings up the VPN and the time zone, runs YouTube, Instagram and TikTok to the last screen before the
press, and nothing is pressed. With the link probe on (default), each platform then restarts its app and reads the
link of the newest post on the profile through the poster's real link-read path, and compares it with the newest
link the journal holds for that account. A platform run passes only when it reached the last screen AND the link
probe read a link of that platform that matches the journal (a link that is not this account's own counts as a
failure). Any failed platform run resets the clean streak. A bare `post` cannot be used: it fails the leak check.

Stop rules: never starts a sitting in the live window (05:30-10:00 WIB), never when the phone lock is held by
someone else (it waits), never touches a space other than the template's.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import statistics
import subprocess
import sys
import time
from datetime import datetime, time as dtime, timedelta
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
PLATFORMS = ("youtube", "instagram", "tiktok")
ALLOWED_USER = 11
STOP_AT = dtime(5, 30)
LIVE_END = dtime(10, 0)


def now_wib() -> datetime:
    from ..window import now_wib as _now

    return _now()


def in_blocked_band(moment: datetime, lead_min: float = 0.0) -> bool:
    """True when [moment, moment + lead] touches the live band 05:30-10:00 WIB."""
    end = moment + timedelta(minutes=lead_min)

    def inside(t: dtime) -> bool:
        return STOP_AT <= t < LIVE_END

    if inside(moment.time()) or inside(end.time()):
        return True
    # the interval jumps over the start of the band (e.g. 05:20 + 15 min is inside; 05:20 + 4 h wraps it)
    return moment.time() < STOP_AT and (end.date() > moment.date() or end.time() >= STOP_AT)


def expected_links(db: Path, brand_hint: str = "vtubers") -> dict[str, str]:
    """The newest `posted` link of each platform for jobs whose id names the brand (the account's own newest)."""
    import sqlite3

    out: dict[str, str] = {}
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        for plat in PLATFORMS:
            for (detail,) in con.execute(
                "select detail from journal where event='posted' and platform=? and (job_id like ? or job_id like 'nfp-real%') order by id desc limit 5",
                (plat, f"%{brand_hint}%"),
            ):
                try:
                    url = (json.loads(detail or "{}") or {}).get("url")
                except ValueError:
                    url = None
                if url:
                    out[plat] = url
                    break
    finally:
        con.close()
    return out


def lock_holder() -> str | None:
    from ..window import PhoneLock

    try:
        lock = PhoneLock(holder="nfp-bench", fallback=REPO / "data" / "phone.lock", pid=0)
        info = lock.read()
        if info is None or lock.is_stale(info):
            return None
        return f"{info.holder} (pid {info.pid}, until {info.until})"
    except Exception:  # noqa: BLE001
        return None


def battery_state() -> tuple[int, bool] | None:
    """(level %, charging) of the one adb device, or None when it cannot be read. Read-only (`dumpsys battery`)."""
    import shutil

    adb = shutil.which("adb") or str(Path.home() / "AppData/Local/Android/Sdk/platform-tools/adb.exe")
    try:
        # Several phones can be listed (the laptop sees more than the robot's): pick the robot's Infinix by model.
        listing = subprocess.run([adb, "devices", "-l"], capture_output=True, text=True, timeout=30).stdout
        serial = next((ln.split()[0] for ln in listing.splitlines() if "X6815D" in ln and " device " in ln), None)
        if serial is None:
            return None   # the robot phone is not on adb: never read another phone
        cmd = [adb, *(["-s", serial] if serial else []), "shell", "dumpsys battery"]
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=30).stdout
    except (OSError, subprocess.TimeoutExpired):
        return None
    m = re.search(r"level:\s*(\d+)", out)
    if not m:
        return None
    powered = bool(re.search(r"(AC|USB|Wireless) powered:\s*true", out))
    return int(m.group(1)), powered


def battery_temp_c() -> float | None:
    """Battery temperature of the robot phone in C (`dumpsys battery`, tenths of a degree), or None. Read-only."""
    import shutil

    adb = shutil.which("adb") or str(Path.home() / "AppData/Local/Android/Sdk/platform-tools/adb.exe")
    try:
        listing = subprocess.run([adb, "devices", "-l"], capture_output=True, text=True, timeout=30).stdout
        serial = next((ln.split()[0] for ln in listing.splitlines() if "X6815D" in ln and " device " in ln), None)
        if serial is None:
            return None
        out = subprocess.run([adb, "-s", serial, "shell", "dumpsys battery"], capture_output=True, text=True, timeout=30).stdout
    except (OSError, subprocess.TimeoutExpired):
        return None
    m = re.search(r"temperature:\s*(\d+)", out)
    return int(m.group(1)) / 10.0 if m else None


def parse_events(lines: list[str]) -> dict:
    """Per platform: reached-the-last-screen, reason, step times, link probe; plus sitting-level errors."""
    plats: dict[str, dict] = {p: {"done": None, "reason": None, "steps": {}, "probe": None} for p in PLATFORMS}
    errors: list[str] = []
    cur = ""
    prev: dict[str, str] = {}
    vpn_rebuilds = 0
    for line in lines:
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        t = ev.get("t")
        if t == "step":
            if ev.get("name") == "start":
                post = ev.get("post") or ""
                cur = {"yo": "youtube", "in": "instagram", "ti": "tiktok"}.get(post[-2:], cur)
                continue
            # a poster's step event has no `post` field: it belongs to the platform that `start` named last
            ms = ev.get("ms")
            if cur in plats and isinstance(ms, (int, float)) and prev.get(cur):
                plats[cur]["steps"][prev[cur]] = plats[cur]["steps"].get(prev[cur], 0) + ms / 1000.0
            prev[cur] = str(ev.get("name"))
        elif t == "done":
            plat = ev.get("platform")
            if plat in plats:
                plats[plat]["done"] = ev.get("outcome")
                plats[plat]["reason"] = ev.get("reason")
        elif t == "link_probe":
            plat = ev.get("platform")
            if plat in plats:
                plats[plat]["probe"] = {k: ev.get(k) for k in ("ok", "url", "match", "s", "error")}
        elif t in ("error", "needs"):
            errors.append(str(ev.get("reason") or ev.get("why") or ev)[:300])
        elif t == "vpn":
            vpn_rebuilds += 1
    return {"platforms": plats, "errors": errors, "vpn_events": vpn_rebuilds}


def judge(platform: dict, probe_on: bool) -> tuple[bool, str]:
    if platform["done"] != "dry_run":
        return False, f"no clean dry run: {platform['done']!r} {platform['reason'] or ''}".strip()
    if probe_on:
        pr = platform["probe"]
        if pr is None:
            return False, "link probe did not run"
        if not pr["ok"]:
            return False, f"link probe failed: {pr.get('error') or 'no link read'}"
        if pr.get("match") is False:
            return False, f"link probe read a link that is not the account's newest post: {pr.get('url')}"
    return True, ""


def run_one(template: dict, idx: int, stamp: str, probe: bool, out_dir: Path, expected: dict[str, str],
            timeout_s: float) -> dict:
    body = json.loads(json.dumps(template))
    # [NFP] a stored template carries an old deadline ("the sitting's deadline has passed"): always give 2 h from now.
    from datetime import datetime, timedelta, timezone
    body["must_finish_by"] = (datetime.now(timezone.utc) + timedelta(hours=2)).isoformat(timespec="seconds")
    body["job_id"] = f"nfp-bench-{stamp}-{idx:02d}"
    for post in body["posts"]:
        post["upload_id"] = f"{body['job_id']}-{post['platform'][:2]}"
    if body.get("user") != ALLOWED_USER:
        raise SystemExit(f"refusing: the template's user is {body.get('user')!r}, the bench only runs space {ALLOWED_USER}")
    jf = out_dir / f"sitting-{stamp}-{idx:02d}.json"
    jf.write_text(json.dumps(body, ensure_ascii=False, indent=1), encoding="utf-8")
    env = dict(os.environ)
    env["ROBOTAPP_BUILD_MODE"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    if probe:
        env["ROBOTAPP_NFP_LINK_PROBE"] = "1"
        env["ROBOTAPP_NFP_TRACE"] = str(out_dir)
        env["ROBOTAPP_NFP_EXPECTED"] = json.dumps(expected)
    cmd = [sys.executable, "-m", "robotapp.cli", "sitting", "--file", str(jf), "--dry-run"]
    began = time.monotonic()
    started = now_wib().isoformat(timespec="seconds")
    logf = out_dir / f"sitting-{stamp}-{idx:02d}.out"
    try:
        with logf.open("w", encoding="utf-8") as fh:
            proc = subprocess.run(cmd, cwd=REPO, env=env, stdout=fh, stderr=subprocess.STDOUT, timeout=timeout_s)
        code = proc.returncode
    except subprocess.TimeoutExpired:
        code = -9
    wall = time.monotonic() - began
    lines = logf.read_text(encoding="utf-8", errors="replace").splitlines()
    parsed = parse_events(lines)
    try:
        commit = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=REPO, capture_output=True, text=True,
                                timeout=15).stdout.strip()
        dirty = bool(subprocess.run(["git", "status", "--porcelain", "--", "robotapp"], cwd=REPO, capture_output=True,
                                    text=True, timeout=15).stdout.strip())
    except (OSError, subprocess.TimeoutExpired):
        commit, dirty = "?", False
    result = {"idx": idx, "job": body["job_id"], "started": started, "commit": commit + ("+dirty" if dirty else ""),
              "exit": code, "wall_s": round(wall, 1),
              "errors": parsed["errors"], "vpn_events": parsed["vpn_events"], "platforms": {}}
    for plat, info in parsed["platforms"].items():
        ok, why = judge(info, probe)
        result["platforms"][plat] = {"ok": ok, "why": why, "steps": {k: round(v, 1) for k, v in info["steps"].items()},
                                     "probe": info["probe"], "done": info["done"]}
    result["clean"] = all(p["ok"] for p in result["platforms"].values()) and code == 0
    result["locked"] = code == 4
    return result


def summarize(records: list[dict]) -> str:
    real = [r for r in records if not r.get("locked")]
    out = [f"sittings: {len(real)} (clean {sum(1 for r in real if r['clean'])}), "
           f"longest clean streak {_longest(real)}, current streak {_current(real)}"]
    if real:
        out.append(f"time per sitting: median {statistics.median(r['wall_s'] for r in real) / 60:.1f} min, "
                   f"mean {statistics.mean(r['wall_s'] for r in real) / 60:.1f} min")
    out.append("")
    out.append("| platform | runs | ok | fail | rate | link probe s (median) | steps (median s) |")
    out.append("|---|---|---|---|---|---|---|")
    for plat in PLATFORMS:
        rows = [r["platforms"][plat] for r in real if plat in r["platforms"]]
        if not rows:
            continue
        ok = sum(1 for x in rows if x["ok"])
        pr = [x["probe"]["s"] for x in rows if x.get("probe") and x["probe"].get("s") is not None]
        steps: dict[str, list[float]] = {}
        for x in rows:
            for k, v in x["steps"].items():
                steps.setdefault(k, []).append(v)
        st = ", ".join(f"{k} {statistics.median(v):.0f}" for k, v in steps.items())
        out.append(f"| {plat} | {len(rows)} | {ok} | {len(rows) - ok} | {100 * ok / len(rows):.0f}% | "
                   f"{statistics.median(pr) if pr else '-'} | {st} |")
    fails = [(r["job"], p, x["why"]) for r in real for p, x in r["platforms"].items() if not x["ok"]]
    if fails:
        out.append("")
        out.append("failures:")
        out.extend(f"- {j} {p}: {w}" for j, p, w in fails[-20:])
    return "\n".join(out)


def _longest(rs: list[dict]) -> int:
    best = cur = 0
    for r in rs:
        cur = cur + 1 if r["clean"] else 0
        best = max(best, cur)
    return best


def _current(rs: list[dict]) -> int:
    cur = 0
    for r in rs:
        cur = cur + 1 if r["clean"] else 0
    return cur


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--template", help="a sitting JSON for vtubers (space 11) with youtube/instagram/tiktok rows")
    ap.add_argument("--n", type=int, default=30)
    ap.add_argument("--no-probe", action="store_true", help="skip the link-read probe")
    ap.add_argument("--summary", help="print the summary of a bench .jsonl and exit")
    ap.add_argument("--out", default=str(REPO / "data" / "nfp"))
    ap.add_argument("--until-streak", type=int, default=0, help="stop once this many clean sittings in a row")
    ap.add_argument("--timeout-min", type=float, default=40.0)
    ap.add_argument("--platforms", default="", help="dev loop: only these platforms, e.g. instagram (a streak needs all three)")
    ap.add_argument("--max-start-temp", type=float, default=41.0, help="wait (no sitting) while the phone is hotter than this (C)")
    ap.add_argument("--min-battery", type=int, default=34, help="wait (no sitting) below this level, charging or not")
    args = ap.parse_args(argv)
    if args.summary:
        recs = [json.loads(x) for x in Path(args.summary).read_text(encoding="utf-8").splitlines() if x.strip()]
        print(summarize(recs))
        return 0
    if not args.template:
        ap.error("--template is required")
    template = json.loads(Path(args.template).read_text(encoding="utf-8"))
    if args.platforms:
        keep = {p.strip() for p in args.platforms.split(",") if p.strip()}
        template["posts"] = [p for p in template["posts"] if p["platform"] in keep]
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%m%d-%H%M")
    jsonl = out_dir / f"bench-{stamp}.jsonl"
    records: list[dict] = []
    expected = expected_links(REPO / "data" / "robot.db")
    print(f"bench {stamp}: expected links {sorted(expected)}; writing {jsonl}", flush=True)
    idx = 0
    waits = 0
    while idx < args.n:
        avg = statistics.mean(r["wall_s"] for r in records) / 60 if records else 15.0
        if in_blocked_band(now_wib(), lead_min=avg + 2):
            print(f"stop: {now_wib():%H:%M} WIB is too close to the live window (05:30-10:00); "
                  f"a sitting takes about {avg:.0f} min", flush=True)
            break
        if (out_dir / "STOP").exists():
            print("stop: the file data/nfp/STOP exists (a graceful stop between two sittings)", flush=True)
            break
        state = battery_state()
        if state and state[0] < args.min_battery:
            # (charging or not, the robot guard stops a sitting under 30 %) A flat battery is a physical stop (the robot's own guard is 30 %), not a posting failure: wait for a
            # charger instead of starting a sitting that the guard would stop and the streak would count.
            print(f"waiting: battery {state[0]} % and not charging (needs {args.min_battery} %)", flush=True)
            time.sleep(300)
            continue
        temp = battery_temp_c()
        if temp is not None and temp > args.max_start_temp:
            # A hot phone is a physical stop (the robot's hard stop is 46.5 C and is never changed), like a flat battery:
            # let it cool, idle on the owner space, instead of starting a sitting that the heat guard stops.
            print(f"waiting: phone {temp:.1f} C (starts below {args.max_start_temp} C)", flush=True)
            time.sleep(120)
            continue
        holder = lock_holder()
        if holder:
            waits += 1
            print(f"waiting: the phone lock is held by {holder} (wait {waits})", flush=True)
            time.sleep(60)
            if waits > 120:
                break
            continue
        idx += 1
        rec = run_one(template, idx, stamp, not args.no_probe, out_dir, expected, args.timeout_min * 60)
        if rec["locked"]:
            idx -= 1
            time.sleep(30)
            continue
        records.append(rec)
        with jsonl.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
        flags = " ".join(f"{p[:2]}={'ok' if x['ok'] else 'FAIL'}" for p, x in rec["platforms"].items())
        print(f"#{idx} {rec['job']} exit={rec['exit']} {rec['wall_s'] / 60:.1f} min {flags} "
              f"streak={_current(records)}", flush=True)
        for p, x in rec["platforms"].items():
            if not x["ok"]:
                print(f"   {p}: {x['why']}", flush=True)
        if args.until_streak and _current(records) >= args.until_streak:
            break
    print(summarize(records))
    return 0 if records and all(r["clean"] for r in records[-1:]) else 1


if __name__ == "__main__":
    raise SystemExit(main())

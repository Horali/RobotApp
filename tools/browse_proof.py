"""Browse-only live proof for the posting browse (warmup fix S5, 2026-12-13). It NEVER posts.

Why this exists: a `--dry-run` sitting skips the upload-sandwich browse, and `tools/robot_rehearsal.py` stops at
"still warming up" for a brand that is still in warmup. This tool opens each app in the test space, puts it on the
browse surface (`robotapp.browse_surface.start_browse`), prints which proof held (selected flag or label), then runs a
short `engage` with the niche browse and no likes.

    python tools/browse_proof.py --platform instagram tiktok youtube --minutes 0.8

Rules built in: only Android user 11 (vtubers); refused 05:30-10:00 WIB; takes the phone lock (waits, never breaks
it); refuses when the space VPN is down or the battery is 45 C or more; no write of any kind (max_likes = 0);
always leaves the space at the end. Run it with the venv python from the RobotApp folder.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import datetime, time as dtime
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
os.environ["ROBOTAPP_BUILD_MODE"] = "1"  # inspection use of the phone outside the post window (this tool never posts)

from robotapp import cli  # noqa: E402
from robotapp.browse_niche import make_niche_browse  # noqa: E402
from robotapp.browse_surface import BrowseConfig, NEW_SURFACE, _TAB, _app_elements, start_browse  # noqa: E402
from robotapp.config import Settings  # noqa: E402
from robotapp.engage import engage_detailed  # noqa: E402
from robotapp.journal import Journal  # noqa: E402
from robotapp.post.base import ensure_input_driver_started  # noqa: E402
from robotapp.post.instagram import INSTAGRAM, InstagramPoster  # noqa: E402
from robotapp.post.permissions import grant_all  # noqa: E402
from robotapp.post.tiktok import TikTokPoster, tiktok_package  # noqa: E402
from robotapp.post.youtube import YOUTUBE, YouTubePoster  # noqa: E402
from robotapp.spaces import wake_screen_stealth  # noqa: E402
from robotapp.vpn import vpn_state  # noqa: E402
from robotapp.window import WIB, PhoneLock  # noqa: E402

TEST_USER = 11
TEST_BRAND = "vtubers"
BLOCKED = (dtime(5, 30), dtime(10, 0))


def _emit(event: dict) -> None:
    print("EVENT " + json.dumps(event, ensure_ascii=False)[:400], flush=True)


def _tab_report(screen, platform: str) -> str:
    label, _band = _TAB[platform]
    rows = []
    for e in _app_elements(list(screen.elements() or [])):
        if e.says(label) or (platform == "instagram" and e.says("Home")) or (platform == "youtube" and e.says("Home")):
            rows.append(f"{(e.text or e.desc)!r} selected={e.selected} y={e.bounds[1]}")
    return "; ".join(rows) or "(no tab element found)"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--platform", nargs="+", choices=sorted(NEW_SURFACE), default=sorted(NEW_SURFACE))
    ap.add_argument("--minutes", type=float, default=0.8, help="engage minutes per app (default 0.8)")
    ap.add_argument("--user", type=int, default=TEST_USER)
    ap.add_argument("--old", action="store_true", help="prove the OLD browse instead (control run)")
    args = ap.parse_args(argv)

    if args.user != TEST_USER:
        print(f"refused: this tool only runs in Android user {TEST_USER} (vtubers)")
        return 2
    now = datetime.now(WIB)
    if BLOCKED[0] <= now.time() < BLOCKED[1]:
        print(f"refused: {now:%H:%M} WIB is inside 05:30-10:00 (the morning posts use the phone)")
        return 2

    settings = Settings.load()
    settings.ensure_dirs()
    scratch = Path(os.environ.get("TEMP") or ".") / "browse-proof"
    scratch.mkdir(parents=True, exist_ok=True)
    cfg = BrowseConfig() if args.old else BrowseConfig.resolve({"browse_surface": "new", "browse_niche_skip": True}, env={})
    lock = PhoneLock(holder="browse-proof", fallback=settings.data_dir / "phone.lock")
    try:
        lock.acquire(wait_s=60)
    except Exception as exc:  # noqa: BLE001
        print(f"refused: the phone lock is held ({exc})")
        return 3
    rc = 0
    phone = None
    try:
        parsed = cli.parser().parse_args(["screen"])
        phone, _ = cli.build(parsed, settings)
        bat = phone.battery()
        print(f"battery {bat.level}% {bat.temperature_c} C")
        if bat.temperature_c >= 45.0:
            print("refused: the phone is 45 C or more")
            return 4
        cli.enter_space(phone, args.user)
        state = vpn_state(phone, args.user)
        if not state.get("up"):
            print(f"refused: the space VPN is down ({state}); nothing was opened")
            return 5
        screen = cli.screen_for(phone, settings)
        journal = Journal(scratch / "proof.db")
        for platform in args.platform:
            if phone.battery().temperature_c >= 45.0:
                print("stopped: the phone reached 45 C")
                rc = 4
                break
            package = {"instagram": INSTAGRAM, "tiktok": tiktok_package(args.user), "youtube": YOUTUBE}[platform]
            cls = {"instagram": InstagramPoster, "tiktok": TikTokPoster, "youtube": YouTubePoster}[platform]
            poster = cls(phone, screen, journal, f"browse-proof-{platform}", package=package, user=args.user, emit=_emit)
            print(f"== {platform} ({package}) ==", flush=True)
            wake_screen_stealth(phone, user_id=args.user)
            grant_all(phone, package, args.user)
            ensure_input_driver_started(screen)
            phone.start_app(package, args.user)
            time.sleep(7.0)
            print("tabs before:", _tab_report(screen, platform), flush=True)
            res = start_browse(poster, screen, platform, cfg, phase="proof", emit=_emit)
            print(f"surface: wanted={res.wanted} reached={res.reached} proof={res.proof} fallback={res.fallback} {res.detail}", flush=True)
            print("tabs after:", _tab_report(screen, platform), flush=True)
            niche = make_niche_browse(TEST_BRAND, platform, cfg.niche_skip)
            stats = engage_detailed(
                phone, (args.minutes, args.minutes), screen=screen, account_key=f"{TEST_BRAND}:{platform}:proof",
                allow_comment_drawer=False, max_likes=0, platform=platform, package=package, niche=niche,
            )
            print(
                f"engage: {stats.seconds:.0f}s swipes={stats.swipes} regimes={stats.regimes} niche={stats.niche_kinds} "
                f"stopped={stats.stopped_reason}", flush=True,
            )
            try:
                phone.force_stop(package, args.user)
            except Exception as exc:  # noqa: BLE001
                print("force-stop failed:", exc)
    except Exception as exc:  # noqa: BLE001
        print(f"error: {type(exc).__name__}: {exc}")
        rc = 1
    finally:
        if phone is not None:
            try:
                cli.leave_space(phone)
            except Exception as exc:  # noqa: BLE001
                print("leave-space failed:", exc)
        lock.release()
    return rc


if __name__ == "__main__":
    raise SystemExit(main())

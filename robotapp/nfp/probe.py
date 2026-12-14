"""[NFP] Dev loop for the link-read path: run the link probe of one platform N times in space 11.

    python -m robotapp.nfp.probe youtube --n 3 --template docs/never-fail-posting/vtubers_template.json

Nothing is posted: it enters space 11, makes sure the VPN is up, builds the platform's poster and calls
`probe_link()` (restart the app, read the newest post's link). On a failure it saves a screenshot and the XML
dump into data/nfp/probe-fail/. Only space 11 is allowed. Needs BUILD MODE outside 06:00-10:00 (set below).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
PLAT = ("youtube", "instagram", "tiktok")


def _install_trace(screen, path: Path) -> None:
    """Write every screen read (non-system texts, short) and every tap to `path` - the evidence for a failed read."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("", encoding="utf-8")
    log = path.open("a", encoding="utf-8", buffering=1)
    real_elements, real_tap = screen.elements, screen.tap
    real_back = getattr(screen, "press_back", None)

    def label(e) -> str:
        return (e.text or e.desc or "").replace("\n", " ")[:40]

    def elements(*a, **k):
        els = real_elements(*a, **k)
        keep = [label(e) for e in els if label(e) and "systemui" not in (e.resource_id or "")][:18]
        log.write(f"{time.strftime('%H:%M:%S')} SCREEN {keep}\n")
        return els

    def tap(element, *a, **k):
        log.write(f"{time.strftime('%H:%M:%S')} TAP {label(element)!r} {element.bounds}\n")
        return real_tap(element, *a, **k)

    screen.elements, screen.tap = elements, tap
    if real_back:
        def back(*a, **k):
            log.write(f"{time.strftime('%H:%M:%S')} BACK\n")
            return real_back(*a, **k)
        screen.press_back = back


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("platform", choices=PLAT)
    ap.add_argument("--n", type=int, default=1)
    ap.add_argument("--template", default=str(REPO / "docs" / "never-fail-posting" / "vtubers_template.json"))
    ap.add_argument("--keep-space", action="store_true")
    args = ap.parse_args(argv)
    os.environ["ROBOTAPP_BUILD_MODE"] = "1"
    os.environ.setdefault("PYTHONIOENCODING", "utf-8")

    from .. import cli
    from ..secrets import Chameleon
    from ..config import Settings
    from ..journal import Journal
    from ..post.instagram import InstagramPoster
    from ..post.tiktok import TikTokPoster
    from ..post.youtube import YouTubePoster
    from . import bench

    tmpl = json.loads(Path(args.template).read_text(encoding="utf-8"))
    user = int(tmpl["user"])
    if user != 11:
        raise SystemExit("the probe only runs in space 11")
    settings = Settings.load()
    ns = argparse.Namespace(fake=False, json=False, dry_run=True)
    phone, _ = cli.build(ns, settings, sync_wifi=False)
    cli._wake_screen(phone)
    cli.enter_space(phone, user)
    screen = cli.screen_for(phone, settings)
    chameleon = Chameleon(settings.chameleon_url, settings.chameleon_token)
    journal = Journal(settings.db_path)
    events: list[dict] = []
    emit = events.append
    if not cli.ensure_vpn(phone, screen, chameleon, settings, user, tmpl.get("proxy_id"), emit):
        print("the space's VPN is not up; stop", file=sys.stderr)
        return 2
    expected = bench.expected_links(settings.db_path).get(args.platform)
    fail_dir = settings.data_dir / "nfp" / "probe-fail"
    fail_dir.mkdir(parents=True, exist_ok=True)
    kw = dict(user=user, emit=emit, shots_dir=settings.shots_dir, incidents_dir=settings.data_dir / "incidents")
    job = f"nfp-probe-{int(time.time())}"
    poster = {
        "youtube": lambda: YouTubePoster(phone, screen, journal, job, package="com.google.android.youtube", **kw),
        "instagram": lambda: InstagramPoster(phone, screen, journal, job, package="com.instagram.android", **kw),
        "tiktok": lambda: TikTokPoster(phone, screen, journal, job, package=tmpl.get("tiktok_package") or
                                       cli.tiktok_package(user), **kw),
    }[args.platform]()
    trace = settings.data_dir / "nfp" / f"trace-{args.platform}.txt"
    _install_trace(screen, trace)
    if args.platform in ("tiktok", "youtube"):
        poster._probe_handle = next((str(x.get("account_handle") or "") for x in tmpl["posts"]
                                     if x["platform"] == args.platform), "")
    ok_n = 0
    try:
        for i in range(1, args.n + 1):
            res = poster.probe_link(expected)
            good = res["ok"] and res.get("match") is not False
            ok_n += good
            print(f"#{i} {'OK' if good else 'FAIL'} {json.dumps(res)}", flush=True)
            if not good:
                stamp = time.strftime("%H%M%S")
                try:
                    screen.screenshot(fail_dir / f"{args.platform}-{stamp}.png")
                    (fail_dir / f"{args.platform}-{stamp}.xml").write_text(screen.dump_xml(), encoding="utf-8")
                except Exception as exc:  # noqa: BLE001
                    print(f"   (no failure dump: {exc})")
    finally:
        if not args.keep_space:
            try:
                cli._cleanup_space(phone, screen=screen, restore_tz=True)
            except Exception:  # noqa: BLE001
                pass
    print(f"{ok_n}/{args.n} ok")
    return 0 if ok_n == args.n else 1


if __name__ == "__main__":
    raise SystemExit(main())

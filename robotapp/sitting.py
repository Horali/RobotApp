"""One brand's sitting: its due posts, in order (PLAN §6.3, §8.2).

A sitting is what ClipMaker asks for: one brand, its posts for today, in the order Instagram → TikTok → YouTube
(US brands) or TikTok → YouTube (G2G). Each post gets its own engagement; the brand's apps are not separated by a
gap, but two brands are (that gap is ClipMaker's job, not the robot's).

The JSON is the contract from §8.2. Step 1 runs TikTok only; the other platforms answer
`failed_before_post` with a clear reason until their steps are built.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from .adb import Phone
from .errors import RobotError
from .journal import Journal
from .media import find_media_uri, push_video
from .post.base import FAILED, POSTED, UNSURE, PostResult, PostSpec
from .post.instagram import INSTAGRAM as INSTAGRAM_PACKAGE, InstagramPoster
from .post.tiktok import TikTokPoster, tiktok_package
from .post.youtube import YOUTUBE as YOUTUBE_PACKAGE, YouTubePoster
from .secrets import Chameleon
from .ui import Screen
from .window import WIB, build_mode, post_allowed

log = logging.getLogger("robotapp")

PROTO = 1


@dataclass
class Sitting:
    job_id: str
    brand: str
    posts: list[PostSpec]
    user: int | None = None
    time_zone: str = "Asia/Jakarta"
    engage_minutes: tuple[float, float] = (3.0, 5.0)
    must_finish_by: datetime | None = None
    read_views: list[dict] = field(default_factory=list)
    proxy_id: str = ""   # the space's Chameleon proxy: lets a dead VPN be rebuilt before the first post
    tiktok_package: str = ""  # the brand's own TikTok build; empty = the default for the user
    # After the last post: stay in the space until ClipMaker writes this file (every post confirmed live)
    # or hold_minutes pass. 2026-12-01: uploads froze when the robot left the space (Android stops it).
    release_file: str = ""
    hold_minutes: float = 0.0

    @classmethod
    def from_json(cls, body: dict) -> "Sitting":
        if body.get("proto") != PROTO:
            raise RobotError(f"unknown protocol version: {body.get('proto')!r} (this robot speaks {PROTO})")
        job_id = str(body.get("job_id") or "").strip()
        if not job_id:
            raise RobotError("the sitting has no job_id")
        posts = []
        for row in body.get("posts") or []:
            posts.append(
                PostSpec(
                    upload_id=str(row.get("upload_id") or ""),
                    platform=str(row.get("platform") or ""),
                    video=Path(row.get("video") or ""),
                    length_s=float(row["length_s"]) if row.get("length_s") else None,
                    caption=str(row.get("caption") or ""),
                    hashtags=[str(t) for t in (row.get("hashtags") or [])],
                    title=str(row.get("title") or ""),
                    sound=row.get("sound"),
                    sound_required=bool(row.get("sound_required")),
                    pinned_comment=str(row.get("pinned_comment") or ""),
                    expect_handle=str(row.get("account_handle") or ""),
                )
            )
        window = tuple(body.get("engage_minutes") or (3, 5))
        finish = body.get("must_finish_by")
        deadline = datetime.fromisoformat(finish.replace("Z", "+00:00")) if finish else None
        if deadline is not None and deadline.tzinfo is None:
            deadline = deadline.replace(tzinfo=WIB)
        return cls(
            job_id=job_id,
            brand=str(body.get("brand") or ""),
            posts=posts,
            user=int(body["user"]) if body.get("user") is not None else None,
            time_zone=str(body.get("time_zone") or "Asia/Jakarta"),
            engage_minutes=(float(window[0]), float(window[1])),
            must_finish_by=deadline,
            read_views=list(body.get("read_views") or []),
            proxy_id=str(body.get("proxy_id") or ""),
            tiktok_package=str(body.get("tiktok_package") or ""),
            release_file=str((body.get("hold") or {}).get("release_file") or ""),
            hold_minutes=float((body.get("hold") or {}).get("max_minutes") or 0),
        )


def run(
    sitting: Sitting,
    phone: Phone,
    screen: Screen,
    journal: Journal,
    chameleon: Chameleon,
    emit,
    shots_dir: Path | None = None,
    dry_run: bool = False,
    vpn_ok=None,
) -> list[PostResult]:
    """Run the sitting. Returns one result per post, in order; emits a `done` event per post.

    ``vpn_ok``: called before every post after the first (the first is checked by the caller); False
    means the space's VPN is down and could not be rebuilt, so that post and the rest are not started.
    2026-12-01: Timmy's VPN dropped mid-sitting and the uploads froze without a word.
    """
    journal.start_job(sitting.job_id, "sitting", brand=sitting.brand, payload={"posts": len(sitting.posts)})
    results: list[PostResult] = []
    # The gallery shows the clip pushed last, so only a repeat of that same clip may skip the push.
    last_video: str | None = None
    last_media_uri: str | None = None
    user = sitting.user if sitting.user is not None else _user_of(phone)

    # Keep the screen on for the whole sitting (measured 2026-11-23 06:05): with the phone charging
    # at 100 %, XOS's own charging screen ("13 / XOS LAUNCHER") takes the foreground mid-flow and the
    # next tap lands on the launcher's app drawer. Stay-awake is the cheap half of the answer; the
    # posters' "is my app still in front" recovery is the other.
    try:
        phone.shell("svc power stayon true", timeout=10)
        phone.shell("input keyevent KEYCODE_WAKEUP", timeout=10)
    except Exception as exc:  # noqa: BLE001 - a sitting must not fail because a wake-up nudge did
        emit({"t": "warning", "name": "stay awake", "reason": str(exc)})

    for index, spec in enumerate(sitting.posts, start=1):
        emit({"t": "step", "job": sitting.job_id, "post": spec.upload_id, "n": index, "of": len(sitting.posts), "name": "start"})
        if not post_allowed() and not build_mode():
            result = PostResult(spec.upload_id, spec.platform, FAILED, reason="past 09:55 WIB: no post today")
            emit(result.as_event())
            results.append(result)
            continue
        if sitting.must_finish_by and datetime.now(WIB) >= sitting.must_finish_by:
            result = PostResult(spec.upload_id, spec.platform, FAILED, reason="the sitting's deadline has passed")
            emit(result.as_event())
            results.append(result)
            continue

        if index > 1 and vpn_ok is not None and not vpn_ok():
            result = PostResult(spec.upload_id, spec.platform, FAILED,
                                reason="the space's VPN dropped and could not be rebuilt: not posting")
            emit(result.as_event())
            results.append(result)
            continue

        if spec.video and spec.video.exists():
            video_key = str(spec.video)
            if video_key != last_video:
                # Logged before and after: a push over Wi-Fi can take a minute, and the stall watch reads the log.
                size_mb = spec.video.stat().st_size / 1e6
                log.info("pushing %s (%.1f MB) to the phone", spec.video.name, size_mb)
                emit({"t": "info", "name": "pushing video", "mb": round(size_mb, 1)})
                began = time.monotonic()
                remote = push_video(phone, spec.video, user)
                last_video = video_key
                last_media_uri = find_media_uri(phone, user, remote)
                log.info("pushed in %.1fs", time.monotonic() - began)
                emit({"t": "info", "name": "video pushed", "remote": remote, "media_uri": last_media_uri})
            spec.media_uri = last_media_uri

        if spec.platform == "tiktok":
            package = sitting.tiktok_package or tiktok_package(user)
            poster = TikTokPoster(
                phone, screen, journal, sitting.job_id, package=package, user=user, emit=emit, shots_dir=shots_dir
            )
        elif spec.platform == "instagram":
            poster = InstagramPoster(
                phone, screen, journal, sitting.job_id, package=INSTAGRAM_PACKAGE, user=user, emit=emit, shots_dir=shots_dir
            )
        elif spec.platform == "youtube":
            poster = YouTubePoster(
                phone, screen, journal, sitting.job_id, package=YOUTUBE_PACKAGE, user=user, emit=emit, shots_dir=shots_dir
            )
        else:
            result = PostResult(
                spec.upload_id,
                spec.platform,
                FAILED,
                reason=f"the {spec.platform} flow is not built yet",
            )
            emit(result.as_event())
            results.append(result)
            continue
        result = poster.post(spec, dry_run=dry_run)
        emit(result.as_event())
        results.append(result)

    journal.set_state(sitting.job_id, "done" if all(r.ok for r in results) else "finished_with_failures")
    if not dry_run and any(r.outcome in (POSTED, UNSURE) for r in results):
        hold(sitting, emit, vpn_ok=vpn_ok)
    return results


def hold(sitting: Sitting, emit, vpn_ok=None, clock=time.monotonic, sleep=time.sleep, beat_s: float = 30.0,
         vpn_every_s: float = 60.0) -> str:
    """Keep the space in front until ClipMaker says every post is live, or the hold time ends.

    A space put in the background pauses its uploads (Android stops background users). The VPN is
    checked every minute meanwhile, because a dropped VPN freezes an upload just as well. Returns
    "released", "timeout" or "off" (no hold asked for). Emits a step every ``beat_s`` so a watcher
    sees the robot is alive.
    """
    if not sitting.release_file or sitting.hold_minutes <= 0:
        return "off"
    release = Path(sitting.release_file)
    started = clock()
    last_vpn = started
    limit = sitting.hold_minutes * 60.0
    emit({"t": "step", "job": sitting.job_id, "name": "holding", "max_minutes": sitting.hold_minutes})
    while True:
        if release.exists():
            emit({"t": "info", "name": "hold released", "waited_s": round(clock() - started)})
            return "released"
        waited = clock() - started
        if waited >= limit:
            emit({"t": "warning", "name": "hold timeout", "waited_s": round(waited)})
            return "timeout"
        if vpn_ok is not None and clock() - last_vpn >= vpn_every_s:
            last_vpn = clock()
            if not vpn_ok():
                emit({"t": "warning", "name": "vpn down while holding", "user": sitting.user})
        sleep(beat_s)
        emit({"t": "step", "job": sitting.job_id, "name": "holding", "waited_s": round(clock() - started)})


def _user_of(phone: Phone) -> int:
    try:
        return phone.current_user()
    except Exception:  # noqa: BLE001 - a phone that cannot answer is the owner's
        return 0

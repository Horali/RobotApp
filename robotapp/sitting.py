"""One brand's sitting: its due posts, in order (PLAN §6.3, §8.2).

A sitting is what ClipMaker asks for: one brand, its posts for today, in the order Instagram → TikTok → YouTube
(US brands) or TikTok → YouTube (G2G). Each post gets its own engagement; the brand's apps are not separated by a
gap, but two brands are (that gap is ClipMaker's job, not the robot's).

The JSON is the contract from §8.2. Step 1 runs TikTok only; the other platforms answer
`failed_before_post` with a clear reason until their steps are built.
"""

from __future__ import annotations

import concurrent.futures
import logging
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

from . import gates
from .adb import LINK_DEAD_LIMIT_S, AdbError, AdbLinkLostError, AdbPhone, Phone
from .browse_niche import make_niche_browse
from .browse_surface import OLD as BROWSE_OLD, BrowseConfig, start_browse
from .config import Settings
from .engage import engage
from .errors import NeedsHuman, NonRecoverableStop, RobotError
from .health import attach_in_run_health_guard
from .incidents import save_incident
from .journal import Journal
from .media import (
    MIN_SANITIZE_BYTES,
    VIDEO_SUFFIXES,
    find_media_uri,
    prune_robot_videos,
    push_video,
    sanitize_video_for_upload,
)
from .post.base import FirstPostExpired, RecoveryBlocked, FAILED, POSTED, UNSURE, PostResult, PostSpec, bring_app_to_front, poll_adaptive, url_matches_platform
from .post.instagram import INSTAGRAM as INSTAGRAM_PACKAGE, InstagramPoster
from .post.tiktok import TikTokPoster, tiktok_package
from .post.youtube import YOUTUBE as YOUTUBE_PACKAGE, YouTubePoster
from .recovery import detect_non_recoverable
from .recovery_flags import read_recovery_flag, scale_cap
from .secrets import Chameleon
from .spaces import restore_screen_timeout, wake_screen_stealth
from .ui import Screen
from .upload_watch import (
    AT_100_REAL_TX_BYTES,
    STALLED_PROGRESS_S,
    STUCK_100_DONE_S,
    UploadProgressTracker,
    beat_fields,
    read_tx_bytes,
    read_upload_notifications,
)
_UW_READ_TX_BYTES = read_tx_bytes
_UW_READ_UPLOAD_NOTIFICATIONS = read_upload_notifications
from .vpn import NETWORK_MODE_TUN, check_network_mode_for_platforms
from .window import WIB, build_mode, no_post_after, post_allowed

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
    pre_browse_minutes: tuple[float, float] = (0.0, 0.0)   # Upload Sandwich pre-upload browse (later apps: 2-4 min)
    first_pre_browse_minutes: tuple[float, float] = (0.0, 0.0)  # First app of sitting pre-browse (3-5 min; 05-opus-reply §4)
    post_stay_minutes: tuple[float, float] = (0.0, 0.0)    # Upload Sandwich post-publish stay-on-app browse (3-5 min)
    pre_browse_max_likes: int = 0                          # Safe mid-screen double-tap likes during pre-browse (0-2)
    post_stay_wait_upload: bool = False                    # Keep scrolling calmly until upload notification is done
    must_finish_by: datetime | None = None
    read_views: list[dict] = field(default_factory=list)
    proxy_id: str = ""   # the space's Chameleon proxy: lets a dead VPN be rebuilt before the first post
    network_mode: str = NETWORK_MODE_TUN  # "router_ssid" (OpenWrt upstream, zero tun0) or "tun" (legacy SFA)
    router_ssid: str = ""
    router_password: str = ""
    router_security: str = "wpa2"
    expected_ip: str = ""
    tiktok_package: str = ""  # the brand's own TikTok build; empty = the default for the user
    # After the last post: stay in the space until ClipMaker writes this file (every post confirmed live)
    # or hold_minutes pass. 2026-12-01: uploads froze when the robot left the space (Android stops it).
    release_file: str = ""
    hold_minutes: float = 0.0
    budget_minutes: float | None = None
    budget_info: dict = field(default_factory=dict)
    browse_raw: dict = field(default_factory=dict)  # `upload_sandwich.browse_surface` / `browse_niche_skip` (S5 switches)
    brand_file: str = ""  # optional path to presets/brands/<brand_id>.json for runtime registration

    @classmethod
    def from_json(cls, body: dict) -> "Sitting":
        if body.get("proto") != PROTO:
            raise RobotError(f"unknown protocol version: {body.get('proto')!r} (this robot speaks {PROTO})")
        job_id = str(body.get("job_id") or "").strip()
        if not job_id:
            raise RobotError("the sitting has no job_id")
        posts = []
        for row in body.get("posts") or []:
            valid_until = None
            if "first_post_valid_until" in row:
                try:
                    valid_until = datetime.fromisoformat(row["first_post_valid_until"])
                except (TypeError, ValueError) as exc:
                    raise RobotError("invalid first-post check deadline") from exc
                if valid_until.tzinfo is None:
                    raise RobotError("first-post check deadline needs a time zone")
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
                    profile_id=str(row.get("profile_id") or ""),
                    first_post_valid_until=valid_until,
                )
            )
        window = tuple(body.get("engage_minutes") or (3, 5))
        sandwich = body.get("upload_sandwich") or {}
        raw_pre = sandwich.get("pre_browse_minutes") or body.get("pre_browse_minutes") or (0.0, 0.0)
        raw_first_pre = sandwich.get("first_pre_browse_minutes") or body.get("first_pre_browse_minutes") or (0.0, 0.0)
        raw_post = sandwich.get("post_stay_minutes") or body.get("post_stay_minutes") or (0.0, 0.0)
        pre_browse = (max(0.0, float(raw_pre[0])), max(0.0, float(raw_pre[1])))
        first_pre_browse = (max(0.0, float(raw_first_pre[0])), max(0.0, float(raw_first_pre[1])))
        post_stay = (max(0.0, float(raw_post[0])), max(0.0, float(raw_post[1])))
        pre_max_likes = max(0, int(sandwich.get("pre_browse_max_likes") or body.get("pre_browse_max_likes") or 0))
        browse_raw = (
            {k: sandwich[k] for k in ("browse_surface", "browse_niche_skip") if k in sandwich}
            if isinstance(sandwich, dict)
            else {}
        )
        post_wait_upload = bool(sandwich.get("post_stay_wait_upload") or body.get("post_stay_wait_upload") or False)
        finish = body.get("must_finish_by")
        deadline = datetime.fromisoformat(finish.replace("Z", "+00:00")) if finish else None
        if deadline is not None and deadline.tzinfo is None:
            deadline = deadline.replace(tzinfo=WIB)
        raw_budget = body.get("budget_minutes")
        budget_minutes = float(raw_budget) if isinstance(raw_budget, (int, float)) and raw_budget > 0 else None
        raw_budget_info = body.get("budget_info")
        budget_info = dict(raw_budget_info) if isinstance(raw_budget_info, dict) else {}
        from .warmup import brand_files

        brand_name = str(body.get("brand") or "").strip()
        brand_id_raw = str(body.get("brand_id") or "").strip()
        if brand_files.is_off_limits_ref(brand_name) or brand_files.is_off_limits_ref(brand_id_raw):
            raise RobotError(f"refusing sitting for off-limits brand {brand_id_raw or brand_name!r}")
        brand_file = str(body.get("brand_file") or "").strip()
        if brand_file:
            bf_path = Path(brand_file)
            if not bf_path.is_file():
                raise RobotError(f"brand_file not found: {bf_path}")
            try:
                brand_files.register_brand_file(bf_path)
            except brand_files.BrandFileError as exc:
                raise RobotError(f"invalid brand_file {bf_path}: {exc}") from exc
        return cls(
            job_id=job_id,
            brand=str(body.get("brand") or ""),
            posts=posts,
            user=int(body["user"]) if body.get("user") is not None else None,
            time_zone=str(body.get("time_zone") or "Asia/Jakarta"),
            engage_minutes=(float(window[0]), float(window[1])),
            pre_browse_minutes=pre_browse,
            first_pre_browse_minutes=first_pre_browse,
            post_stay_minutes=post_stay,
            pre_browse_max_likes=pre_max_likes,
            post_stay_wait_upload=post_wait_upload,
            must_finish_by=deadline,
            read_views=list(body.get("read_views") or []),
            proxy_id=str(body.get("proxy_id") or ""),
            network_mode=str(body.get("network_mode") or NETWORK_MODE_TUN),
            router_ssid=str(body.get("router_ssid") or ""),
            router_password=str(body.get("router_password") or ""),
            router_security=str(body.get("router_security") or "wpa2"),
            expected_ip=str(body.get("expected_ip") or ""),
            tiktok_package=str(body.get("tiktok_package") or ""),
            release_file=str((body.get("hold") or {}).get("release_file") or ""),
            hold_minutes=float((body.get("hold") or {}).get("max_minutes") or 0),
            budget_minutes=budget_minutes,
            budget_info=budget_info,
            browse_raw=browse_raw,
            brand_file=brand_file,
        )



CLIP_PREP_WAIT_S = 900.0  # one re-encode may take two attempts (300 s + 600 s) on a busy laptop
CLIP_PREP_SLICE_S = 60.0


def _wait_clip_prep(future: "concurrent.futures.Future", name: str, *, total_s: float = CLIP_PREP_WAIT_S,
                    slice_s: float = CLIP_PREP_SLICE_S) -> None:
    """Wait for the background clip prep in slices, with a log line each slice (the stall watch reads the log).

    2026-12-14: a fixed 120 s wait gave up while ffmpeg still ran, and push_video then started a second ffmpeg."""
    waited = 0.0
    while True:
        try:
            future.result(timeout=slice_s)
            return
        except concurrent.futures.TimeoutError:
            waited += slice_s
            if waited >= total_s:
                raise
            log.info("sitting: still preparing %s (%d s)", name, int(waited))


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
    incidents_dir: Path | None = None,
    reconnect_screen=None,
    cool_space=None,
    skip_poster_engage_with_post_stay: bool | None = None,
    reuse_prebrowse_app: bool | None = None,
) -> list[PostResult]:
    """Run the sitting. Returns one result per post, in order; emits a `done` event per post.

    ``vpn_ok``: called before every post after the first (the first is checked by the caller); False
    means the space's VPN is down and could not be rebuilt, so that post and the rest are not started.
    2026-12-01: Timmy's VPN dropped mid-sitting and the uploads froze without a word.

    A `NonRecoverableStop` (self-healing §6, Rule 6) ends the sitting: a `needs` event goes out once,
    the posts that were never pressed get no `done` event (ClipMaker puts them back on the line), and
    the stop is re-raised for `cmd_sitting` to answer with `EXIT_NEEDS`.
    """
    journal.start_job(
        sitting.job_id,
        "sitting",
        brand=sitting.brand,
        payload={"posts": len(sitting.posts), "user": sitting.user},
    )
    results: list[PostResult] = []
    inc_dir = incidents_dir or ((shots_dir.parent / "incidents") if shots_dir else Path("data") / "incidents")
    user = sitting.user if sitting.user is not None else _user_of(phone)

    now_wib = datetime.now(WIB)
    if sitting.budget_minutes is not None and sitting.budget_minutes > 0:
        budget_deadline = now_wib + timedelta(minutes=float(sitting.budget_minutes))
        if sitting.must_finish_by is None or budget_deadline < sitting.must_finish_by:
            sitting.must_finish_by = budget_deadline
    eff_budget_min: float | None = sitting.budget_minutes
    if eff_budget_min is None and sitting.must_finish_by is not None:
        eff_budget_min = max(0.0, (sitting.must_finish_by - now_wib).total_seconds() / 60.0)
    finish_label = (
        sitting.must_finish_by.astimezone(WIB).strftime("%H:%M WIB")
        if sitting.must_finish_by is not None
        else "none"
    )
    log.info(
        "sitting budget: brand=%s user=%s posts=%d budget=%s min (finish_by=%s, hold_max=%.1f min)",
        sitting.brand or sitting.job_id,
        user,
        len(sitting.posts),
        f"{eff_budget_min:.1f}" if eff_budget_min is not None else "unbounded",
        finish_label,
        sitting.hold_minutes,
    )
    emit({
        "t": "info",
        "name": "sitting_budget",
        "job": sitting.job_id,
        "brand": sitting.brand,
        "user": user,
        "posts": len(sitting.posts),
        "budget_minutes": round(eff_budget_min, 1) if eff_budget_min is not None else None,
        "must_finish_by": sitting.must_finish_by.isoformat() if sitting.must_finish_by else None,
        "hold_minutes": sitting.hold_minutes,
        **({k: v for k, v in sitting.budget_info.items()} if sitting.budget_info else {}),
    })

    # Overlap laptop-side FFmpeg SEI sanitization with phone wake/network/prune checks for real clips.
    sanitize_executor: concurrent.futures.ThreadPoolExecutor | None = None
    sanitize_futures: dict[str, concurrent.futures.Future] = {}
    if not dry_run:
        seen_paths: set[str] = set()
        clips_to_prep: list[Path] = []
        for spec in sitting.posts:
            if not spec.video:
                continue
            key = str(spec.video)
            if key in seen_paths:
                continue
            seen_paths.add(key)
            try:
                if (
                    spec.video.exists()
                    and spec.video.suffix.lower() in VIDEO_SUFFIXES
                    and spec.video.stat().st_size >= MIN_SANITIZE_BYTES
                ):
                    clips_to_prep.append(spec.video)
            except OSError:
                pass
        if clips_to_prep:
            sanitize_executor = concurrent.futures.ThreadPoolExecutor(max_workers=1, thread_name_prefix="media-prep")
            for clip in clips_to_prep:
                sanitize_futures[str(clip)] = sanitize_executor.submit(sanitize_video_for_upload, clip)

    # Wake the display cleanly WITHOUT `svc power stayon true` (Overt/freeRASP flags stay_on_while_plugged_in != 0).
    # Extend `screen_off_timeout` during the sitting and restore it in `finally`.
    prev_timeout: str | None = None
    try:
        prev_timeout = wake_screen_stealth(phone, user_id=user, extend_timeout_ms=300000)
    except Exception as exc:  # noqa: BLE001 - a sitting must not fail because a wake-up nudge did
        emit({"t": "warning", "name": "stay awake", "reason": str(exc)})

    def _restore_timeout_safe() -> None:
        guard = getattr(phone, "guard", None)
        cleanup_fn = getattr(guard, "cleanup", None)
        from contextlib import nullcontext

        with cleanup_fn() if callable(cleanup_fn) else nullcontext():
            restore_screen_timeout(phone, user, prev_timeout)

    try:
        check_network_mode_for_platforms(
            phone,
            user,
            [spec.platform for spec in sitting.posts],
            mode=sitting.network_mode,
            router_ssid=sitting.router_ssid,
            emit=emit,
        )
    except Exception as exc:  # noqa: BLE001 - hard guard (e.g. global http_proxy set) must abort before posting
        from .adb import _is_fatal_adb_guard

        if sanitize_executor is not None:
            sanitize_executor.shutdown(wait=False)
        _restore_timeout_safe()
        if _is_fatal_adb_guard(exc):
            raise
        raise RobotError(str(exc)) from exc

    try:
        from contextlib import nullcontext

        if skip_poster_engage_with_post_stay is None or reuse_prebrowse_app is None:
            loaded_settings = Settings.load()
            if skip_poster_engage_with_post_stay is None:
                skip_poster_engage_with_post_stay = loaded_settings.skip_poster_engage_with_post_stay
            if reuse_prebrowse_app is None:
                reuse_prebrowse_app = loaded_settings.reuse_prebrowse_app
        existing_guard = getattr(phone, "health_guard", None)
        guard_cm = (
            nullcontext(existing_guard)
            if existing_guard is not None
            else attach_in_run_health_guard(phone, screen, target_user=user, emit=emit)
        )
        with guard_cm as active_guard:
            if active_guard is not None:
                active_guard.attach_screen(screen)
            return _run_posts(
                sitting, phone, screen, journal, chameleon, emit,
                shots_dir=shots_dir, dry_run=dry_run, vpn_ok=vpn_ok, inc_dir=inc_dir,
                reconnect_screen=reconnect_screen, cool_space=cool_space, user=user, results=results,
                sanitize_futures=sanitize_futures,
                skip_poster_engage_with_post_stay=bool(skip_poster_engage_with_post_stay),
                reuse_prebrowse_app=bool(reuse_prebrowse_app),
            )
    finally:
        if sanitize_executor is not None:
            sanitize_executor.shutdown(wait=False)
        _restore_timeout_safe()


def _run_posts(
    sitting: Sitting,
    phone: Phone,
    screen: Screen,
    journal: Journal,
    chameleon: Chameleon,
    emit,
    *,
    shots_dir: Path | None,
    dry_run: bool,
    vpn_ok,
    inc_dir: Path,
    reconnect_screen,
    cool_space,
    user: int,
    results: list[PostResult],
    sanitize_futures: dict[str, concurrent.futures.Future] | None = None,
    skip_poster_engage_with_post_stay: bool = False,
    reuse_prebrowse_app: bool = False,
) -> list[PostResult]:
    try:
        browse_cfg = BrowseConfig.resolve(sitting.browse_raw)
    except Exception as exc:  # noqa: BLE001 - a bad switch value must not stop a sitting: the old browse runs
        log.warning("browse: switches unreadable (%s); using the old browse", exc)
        browse_cfg = BrowseConfig()
    last_video: str | None = None
    last_remote: str | None = None
    last_media_uri: str | None = None
    last_posted_pkg: str | None = None
    unsure_pkgs: list[str] = []
    posted_pkgs: list[str] = []
    unconfirmed_posted_pkgs: list[str] = []
    stopped_pkgs: set[str] = set()
    publish_latch: set[str] = set()
    seen_urls: set[str] = set()
    pruned = False
    futile_cool_c: float | None = None   # [NFP] the temperature a cooling that did not help ended at
    for index, spec in enumerate(sitting.posts, start=1):
        package: str | None = None
        emit({"t": "step", "job": sitting.job_id, "post": spec.upload_id, "n": index, "of": len(sitting.posts), "name": "start"})
        try:
            spec.check_first_post()
            spec.check_recovery_flag()
        except (FirstPostExpired, RecoveryBlocked) as exc:
            result = PostResult(spec.upload_id, spec.platform, FAILED, reason=str(exc))
            emit(result.as_event())
            results.append(result)
            continue
        if not post_allowed() and not build_mode():
            result = PostResult(spec.upload_id, spec.platform, FAILED, reason="past 09:55 WIB: no post today")
            emit(result.as_event())
            results.append(result)
            continue
        if sitting.must_finish_by is not None:
            rem_budget_s = (sitting.must_finish_by - datetime.now(WIB)).total_seconds()
            if rem_budget_s <= 0 or (index > 1 and rem_budget_s < 120.0):
                reason = (
                    "the sitting's deadline has passed"
                    if rem_budget_s <= 0
                    else f"sitting time budget reached ({int(max(0.0, rem_budget_s))}s left: deferred to next turn)"
                )
                log.info("sitting: skipping %s (%s) — %s", spec.platform, spec.upload_id, reason)
                result = PostResult(spec.upload_id, spec.platform, FAILED, reason=reason)
                emit(result.as_event())
                results.append(result)
                continue

        try:
            bat = phone.battery()
        except Exception as exc:  # noqa: BLE001 - Guard 0 / 0.5 handles a dead link
            from .adb import _is_fatal_adb_guard

            if _is_fatal_adb_guard(exc):
                raise
            bat = None
        cooled = False
        if bat is not None:
            emit({
                "t": "info",
                "name": "battery check",
                "post": spec.upload_id,
                "platform": spec.platform,
                "temp_c": bat.temperature_c,
                "level": bat.level,
            })
            # [NFP] 2026-12-13: a dry run must behave like the real run it stands for (42 C). At 39.2 the bench spent
            # about two thirds of every sitting waiting. The hard heat stop is untouched (46.5 C, `_guard_phone`).
            cool_trigger_c = 42.0
            should_cool = (
                cool_space is not None
                and bat.temperature_c >= cool_trigger_c
                and (not dry_run or (index > 1 and user != 0))
                # [NFP] 2026-12-13: a cooling that left the phone as hot as it was (a warm room, a case) only cost the
                # space's VPN and a rebuild. Do not repeat it until the phone is a full degree hotter than it was then.
                and (futile_cool_c is None or bat.temperature_c >= futile_cool_c + 1.0)
            )
            if should_cool:
                cooled = True
                new_screen = cool_space()
                if new_screen is not None:
                    screen = new_screen
                try:
                    after_c = phone.battery().temperature_c
                except Exception:  # noqa: BLE001 - the guard below reads the phone again
                    after_c = None
                if after_c is not None and after_c >= bat.temperature_c - 0.5:
                    futile_cool_c = after_c
                    emit({"t": "info", "name": "cooling did not help", "temp_c": after_c})
                if dry_run and last_remote:
                    refreshed = find_media_uri(phone, user, last_remote)
                    if refreshed:
                        last_media_uri = refreshed
                    else:
                        last_video = None
                        last_remote = None
                        last_media_uri = None

        if index > 1 and vpn_ok is not None and not vpn_ok():
            result = PostResult(spec.upload_id, spec.platform, FAILED,
                                reason="the space's VPN dropped and could not be rebuilt: not posting")
            emit(result.as_event())
            results.append(result)
            continue

        try:
            _guard_phone(phone, spec, inc_dir, emit, battery=(None if cooled else bat))
        except NeedsHuman as stop:
            _stop_sitting(
                sitting, spec, stop, journal, emit, results, vpn_ok=vpn_ok, dry_run=dry_run,
                restore_app=lambda: bring_app_to_front(phone, last_posted_pkg, user),
            )
            raise

        if spec.video and spec.video.exists():
            video_key = str(spec.video)
            if video_key != last_video:
                if not pruned or dry_run:
                    prune_robot_videos(phone, user)
                    pruned = True
                if sanitize_futures and video_key in sanitize_futures:
                    try:
                        _wait_clip_prep(sanitize_futures.pop(video_key), spec.video.name)
                    except Exception as exc:  # noqa: BLE001 - push_video will retry/fallback cleanly
                        log.warning("sitting: background clip sanitization fallback (%r)", exc)
                # Logged before and after: a push over Wi-Fi can take a minute, and the stall watch reads the log.
                size_mb = spec.video.stat().st_size / 1e6
                log.info("pushing %s (%.1f MB) to the phone", spec.video.name, size_mb)
                emit({"t": "info", "name": "pushing video", "mb": round(size_mb, 1)})
                began = time.monotonic()
                try:
                    remote = push_video(phone, spec.video, user)
                    last_video = video_key
                    last_remote = remote
                    last_media_uri = find_media_uri(phone, user, remote)
                except AdbError as exc:
                    if not isinstance(exc, AdbLinkLostError) and not getattr(phone, "link_dead_exceeded", lambda: False)():
                        relinker = getattr(phone, "_relink_rounds", None) or getattr(phone, "_relink", None)
                        if callable(relinker) and relinker():
                            try:
                                remote = push_video(phone, spec.video, user)
                                last_video = video_key
                                last_remote = remote
                                last_media_uri = find_media_uri(phone, user, remote)
                                exc = None  # type: ignore[assignment]
                            except AdbError as retry_exc:
                                exc = retry_exc
                    if exc is not None:
                        if isinstance(exc, AdbLinkLostError) or getattr(phone, "link_dead_exceeded", lambda: False)():
                            dead_s = getattr(exc, "dead_s", 0.0) or float(getattr(phone, "link_dead_seconds", lambda: LINK_DEAD_LIMIT_S)())
                            stop = NonRecoverableStop(
                                f"phone ADB link lost for {int(dead_s)} s across all transports: stopping sitting cleanly",
                                scope="phone",
                                kind="adb_lost",
                            )
                            _stop_sitting(
                                sitting, spec, stop, journal, emit, results, vpn_ok=vpn_ok, dry_run=dry_run,
                                restore_app=lambda: bring_app_to_front(phone, last_posted_pkg, user),
                            )
                            raise stop from exc
                        raise
                if user != 0:
                    try:
                        phone.force_stop("com.android.chrome", user)
                    except Exception:  # noqa: BLE001 - best effort RAM/heat trim
                        pass
                log.info("pushed in %.1fs", time.monotonic() - began)
                emit({"t": "info", "name": "video pushed", "remote": remote, "media_uri": last_media_uri})
            spec.media_uri = last_media_uri

        max_upload_wait_s = sitting.hold_minutes * 60.0 if sitting.hold_minutes > 0 else None
        if spec.platform == "tiktok":
            package = sitting.tiktok_package or tiktok_package(user)
            poster = TikTokPoster(
                phone, screen, journal, sitting.job_id, package=package, user=user, emit=emit, shots_dir=shots_dir,
                incidents_dir=inc_dir, ensure_vpn=(vpn_ok if user != 0 else None), reconnect_screen=reconnect_screen,
                publish_latch=publish_latch, cool_down=cool_space, must_finish_by=sitting.must_finish_by,
                max_upload_wait_s=max_upload_wait_s,
            )
        elif spec.platform == "instagram":
            package = INSTAGRAM_PACKAGE
            poster = InstagramPoster(
                phone, screen, journal, sitting.job_id, package=package, user=user, emit=emit, shots_dir=shots_dir,
                incidents_dir=inc_dir, ensure_vpn=(vpn_ok if user != 0 else None), reconnect_screen=reconnect_screen,
                publish_latch=publish_latch, cool_down=cool_space, must_finish_by=sitting.must_finish_by,
                max_upload_wait_s=max_upload_wait_s,
            )
            if chameleon is not None and spec.profile_id and hasattr(poster, "auto_login"):
                def _auto_login_instagram(pid: str = spec.profile_id, pkg: str = package) -> bool:
                    from . import login_policy
                    from .login.instagram import InstagramLogin

                    login_job_id = f"autologin-{sitting.job_id}-{pid[:8]}"
                    device_id = login_policy.phone_device_id(phone)
                    try:
                        email, _ = chameleon.login_identity(pid, "instagram")
                        if not email:
                            log.warning("instagram auto_login: no email in Chameleon for profile %s", pid)
                            return False
                        login_policy.check_login_allowed(
                            journal,
                            platform="instagram",
                            user=user,
                            profile_id=pid,
                            email=email,
                            device_id=device_id,
                            allow_relogin=True,
                        )
                        journal.start_job(
                            login_job_id,
                            "login",
                            brand=sitting.brand,
                            payload={
                                "platform": "instagram",
                                "user": user,
                                "profile": pid,
                                "email": email,
                                "device_id": device_id,
                            },
                        )
                        login = InstagramLogin(
                            phone, screen, chameleon, emit=emit, shots_dir=shots_dir, user=user,
                        )
                        res = login.login(pid, email, pkg)
                    except NeedsHuman as exc:
                        if "captcha" in str(getattr(exc, "kind", "") or "").lower() or "captcha" in (exc.why or "").lower():
                            login_policy.record_captcha_stop(
                                journal,
                                login_job_id,
                                platform="instagram",
                                user=user,
                                profile_id=pid,
                                why=exc.why,
                            )
                        journal.set_state(login_job_id, "needs_human")
                        raise
                    except Exception as exc:  # noqa: BLE001 - fall back to AbortPost on relogin error
                        journal.set_state(login_job_id, "failed")
                        log.warning("instagram auto_login failed for %s: %s", pid, exc)
                        return False
                    if res and res.logged_in:
                        login_policy.record_device_binding(
                            journal,
                            platform="instagram",
                            device_id=device_id,
                            user=user,
                            profile_id=pid,
                            email=email,
                        )
                        journal.set_state(login_job_id, "done")
                        return True
                    journal.set_state(login_job_id, "failed")
                    return False

                poster.auto_login = _auto_login_instagram
        elif spec.platform == "youtube":
            package = YOUTUBE_PACKAGE
            poster = YouTubePoster(
                phone, screen, journal, sitting.job_id, package=package, user=user, emit=emit, shots_dir=shots_dir,
                incidents_dir=inc_dir, ensure_vpn=(vpn_ok if user != 0 else None), reconnect_screen=reconnect_screen,
                publish_latch=publish_latch, cool_down=cool_space, must_finish_by=sitting.must_finish_by,
                max_upload_wait_s=max_upload_wait_s,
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
        # When explicitly enabled (`skip_poster_engage_with_post_stay`, default OFF) and Upload Sandwich
        # `post_stay` will run right after `poster.post()`, skip the poster's legacy `engage()` call
        # so we do not run two back-to-back 3-5 min engage blocks on the same app.
        if not dry_run and skip_poster_engage_with_post_stay and sitting.post_stay_minutes[1] > 0:
            try:
                poster.skip_engage = True
            except Exception:  # noqa: BLE001
                pass
        account_key = f"{sitting.brand}:{spec.platform}:{spec.profile_id or user}"
        raw_pre = (
            sitting.first_pre_browse_minutes
            if index == 1 and sitting.first_pre_browse_minutes[1] > 0
            else sitting.pre_browse_minutes
        )
        browse_now = (not dry_run) or browse_cfg.in_dry_run
        if browse_now and raw_pre[1] > 0:
            bounded_pre = bounded_sandwich_minutes(
                raw_pre,
                datetime.now(WIB),
                sitting.must_finish_by,
                reserve_min=5.0,
            )
            if bounded_pre[1] > 0:
                emit({
                    "t": "step",
                    "job": sitting.job_id,
                    "post": spec.upload_id,
                    "platform": spec.platform,
                    "name": "upload_sandwich_pre_browse",
                    "minutes": list(bounded_pre),
                    "first_app": index == 1,
                })
                log.info(
                    "sitting: pre_browse start for %s %s (%.2f-%.2f min, first_app=%s)",
                    sitting.brand,
                    spec.platform,
                    bounded_pre[0],
                    bounded_pre[1],
                    index == 1,
                )
                try:
                    from .post.base import ensure_input_driver_started
                    from .post.permissions import grant_all

                    wake_screen_stealth(phone, user_id=user)
                    grant_all(phone, package, user)
                    ensure_input_driver_started(screen)
                    phone.start_app(package, user)
                    if isinstance(phone, AdbPhone):
                        cold_wait = 6.5 if spec.platform == "tiktok" else 4.5

                        def _pkg_in_front() -> bool:
                            try:
                                fore_pkg, _ = phone.fore_app()
                                return fore_pkg == package
                            except Exception:  # noqa: BLE001
                                return False

                        poll_adaptive(
                            _pkg_in_front,
                            timeout_s=cold_wait,
                            clock=time.monotonic,
                            sleep=time.sleep,
                            delays=(0.25, 0.4, 0.7, 1.0),
                        )
                    # 2026-12-11: `am start` resumes the app's last page (a profile, an old video page), not
                    # always the feed; browse only on the feed, as post_stay and the posters' own engage do.
                    pre_surface = start_browse(
                        poster, screen, spec.platform, browse_cfg,
                        phase="pre_browse", emit=emit, job=sitting.job_id, post=spec.upload_id,
                    )
                    pre_kw: dict[str, object] = {
                        "stop_at": sitting.must_finish_by,
                        "screen": screen,
                        "account_key": account_key,
                        "platform": spec.platform,
                        "package": package,
                    }
                    if sitting.pre_browse_max_likes > 0 or sitting.first_pre_browse_minutes[1] > 0:
                        # Balanced routine (05-opus-reply §4): 0-2 safe center double-tap likes; no follows/comments.
                        rec_flag = read_recovery_flag(spec.profile_id)
                        pre_likes = 0 if rec_flag.writes_blocked() else scale_cap(sitting.pre_browse_max_likes, rec_flag.factor())
                        pre_kw["max_likes"] = pre_likes
                        pre_kw["allow_comment_drawer"] = False
                    pre_niche = make_niche_browse(sitting.brand, spec.platform, browse_cfg.niche_skip)
                    if pre_niche is not None:
                        pre_kw["niche"] = pre_niche
                    try:
                        engage(phone, bounded_pre, **pre_kw)
                    except TypeError:
                        pre_kw.pop("platform", None)
                        pre_kw.pop("package", None)
                        pre_kw.pop("niche", None)
                        engage(phone, bounded_pre, **pre_kw)
                    if reuse_prebrowse_app and pre_surface.reached != BROWSE_OLD:
                        # The poster expects the Home feed (IG `_open_reel_camera`): leave the browse surface first.
                        back_home = getattr(poster, "_back_to_feed", None)
                        if callable(back_home):
                            try:
                                back_home()
                            except Exception as exc:  # noqa: BLE001
                                log.warning("sitting: could not return to the %s feed after pre_browse: %s", spec.platform, exc)
                    # When explicitly enabled (`reuse_prebrowse_app`, default OFF), keep the running
                    # app session alive straight into posting instead of force-stopping and cold-restarting.
                    if reuse_prebrowse_app:
                        try:
                            poster.already_open = True
                        except Exception:  # noqa: BLE001
                            pass
                    log.info("sitting: pre_browse done for %s %s", sitting.brand, spec.platform)
                except Exception as exc:  # noqa: BLE001 - pre-browse failure must not block the post
                    from .adb import _is_fatal_adb_guard

                    if _is_fatal_adb_guard(exc):
                        raise
                    log.warning("sitting: pre_browse skipped (%s)", exc)
            else:
                log.info(
                    "sitting: pre_browse skipped for %s %s (no time left before window/deadline)",
                    sitting.brand,
                    spec.platform,
                )
        elif browse_now:
            log.info(
                "sitting: pre_browse disabled for %s %s (minutes=%s)",
                sitting.brand,
                spec.platform,
                list(raw_pre),
            )

        try:
            result = poster.post(spec, dry_run=dry_run)
            if dry_run and result.outcome == "dry_run":
                _nfp_link_probe(poster, spec, emit)
        except NeedsHuman as stop:
            _stop_sitting(
                sitting, spec, stop, journal, emit, results, vpn_ok=vpn_ok, dry_run=dry_run,
                restore_app=lambda pkg=(last_posted_pkg or package): bring_app_to_front(phone, pkg, user),
            )
            raise
        except AdbError as exc:
            if isinstance(exc, AdbLinkLostError) or getattr(phone, "link_dead_exceeded", lambda: False)():
                dead_s = getattr(exc, "dead_s", 0.0) or float(getattr(phone, "link_dead_seconds", lambda: LINK_DEAD_LIMIT_S)())
                stop = NonRecoverableStop(
                    f"phone ADB link lost for {int(dead_s)} s across all transports: stopping sitting cleanly",
                    scope="phone",
                    kind="adb_lost",
                )
                _stop_sitting(
                    sitting, spec, stop, journal, emit, results, vpn_ok=vpn_ok, dry_run=dry_run,
                    restore_app=lambda pkg=(last_posted_pkg or package): bring_app_to_front(phone, pkg, user),
                )
                raise stop from exc
            raise
        finally:
            # Propagate any rebound U2Screen from this poster to subsequent posts in the same sitting.
            if getattr(poster, "screen", None) is not None:
                screen = poster.screen
                hg = getattr(phone, "health_guard", None)
                if hg is not None and callable(getattr(hg, "attach_screen", None)):
                    hg.attach_screen(screen)
            if dry_run and not getattr(phone, "link_dead_exceeded", lambda: False)():
                try:
                    phone.force_stop(package, user)
                except Exception:  # noqa: BLE001 - best effort heat trim between dry-run posts
                    pass
        if result.url:
            clean_url = result.url.strip()
            is_http = clean_url.lower().startswith(("http://", "https://"))
            if is_http and (not url_matches_platform(spec.platform, clean_url) or clean_url in seen_urls):
                log.warning("sitting: discarding stale/wrong-platform url %r on %s post %s",
                            clean_url, spec.platform, spec.upload_id)
                result.url = None
                if result.outcome == POSTED:
                    result.outcome = UNSURE
                    result.reason = "posted, discarded stale or wrong-platform URL"
            elif is_http:
                seen_urls.add(clean_url)
        if result.outcome in (POSTED, UNSURE):
            last_posted_pkg = package
            if package:
                publish_latch.add(package)
                stopped_pkgs.discard(package)
                hg = getattr(phone, "health_guard", None)
                if hg is not None and hasattr(hg, "protected_packages"):
                    hg.protected_packages.add(package)
        if result.outcome == POSTED and package and package not in posted_pkgs:
            posted_pkgs.append(package)
        if result.outcome == UNSURE and package and package not in unsure_pkgs:
            unsure_pkgs.append(package)
        post_stay_upload_done = [False]
        stay_now = (not dry_run and result.outcome in (POSTED, UNSURE)) or (dry_run and browse_cfg.in_dry_run)
        if stay_now and sitting.post_stay_minutes[1] > 0:
            bounded_post = bounded_sandwich_minutes(
                sitting.post_stay_minutes,
                datetime.now(WIB),
                sitting.must_finish_by,
                reserve_min=2.0,
            )
            if bounded_post[1] > 0:
                emit({
                    "t": "step",
                    "job": sitting.job_id,
                    "post": spec.upload_id,
                    "platform": spec.platform,
                    "name": "upload_sandwich_post_stay",
                    "minutes": list(bounded_post),
                    "wait_upload": bool(sitting.post_stay_wait_upload),
                })
                cap_min = sitting.hold_minutes if sitting.hold_minutes > 0 else 20.0
                log.info(
                    "sitting: post_stay start for %s %s (%.2f-%.2f min, wait_upload=%s, cap=%.1f min)",
                    sitting.brand,
                    spec.platform,
                    bounded_post[0],
                    bounded_post[1],
                    bool(sitting.post_stay_wait_upload),
                    cap_min,
                )
                try:
                    wake_screen_stealth(phone, user_id=user)
                    bring_app_to_front(phone, package, user)
                    # 2026-12-11: post_stay swiped on the app's own post/upload/profile screen, not the feed,
                    # so 3 swipes "did not change the screen" and the stay ended early (G2G YT 12:06, TT 12:19).
                    # Go back to the feed first, the same way each platform does before its own engage step.
                    # Not after a latch refusal: then no upload runs and the screen is an unposted editor.
                    latch_refused = "already pressed" in str(result.reason or "").lower()
                    if callable(getattr(poster, "_back_to_feed", None)) and not latch_refused:
                        start_browse(
                            poster, screen, spec.platform, browse_cfg,
                            phase="post_stay", emit=emit, job=sitting.job_id, post=spec.upload_id,
                        )
                        # Back presses may drop to the launcher; a background space pauses uploads, so come back.
                        bring_app_to_front(phone, package, user)
                    post_kw: dict[str, object] = {
                        "stop_at": sitting.must_finish_by,
                        "screen": screen,
                        "account_key": account_key,
                        "platform": spec.platform,
                        "package": package,
                    }
                    if sitting.post_stay_wait_upload:
                        rel_path = (
                            Path(sitting.release_file)
                            if (sitting.release_file and index == len(sitting.posts))
                            else None
                        )
                        post_tracker = UploadProgressTracker()

                        def _upload_done(
                            pkg: str = package,
                            rp: Path | None = rel_path,
                            trk: UploadProgressTracker = post_tracker,
                        ) -> bool:
                            if rp is not None and rp.exists():
                                post_stay_upload_done[0] = True
                                return True
                            notif_fn = (
                                read_upload_notifications
                                if read_upload_notifications is not _UW_READ_UPLOAD_NOTIFICATIONS
                                else None
                            )
                            tx_fn = (
                                (lambda p, _pkgs, u: read_tx_bytes(p, user=u))
                                if read_tx_bytes is not _UW_READ_TX_BYTES
                                else None
                            )
                            snap = trk.sample(
                                phone,
                                (pkg,),
                                user,
                                now=time.monotonic(),
                                notif_reader=notif_fn,
                                tx_reader=tx_fn,
                            )
                            if snap.get("sticky_100_done"):
                                log.info(
                                    "sitting: post_stay treating sticky 100%% upload notification on %s as done after %.0fs",
                                    pkg,
                                    trk.stuck_100_s,
                                )
                                post_stay_upload_done[0] = True
                                return True
                            if not snap.get("active"):
                                post_stay_upload_done[0] = True
                                return True
                            if snap.get("stalled"):
                                log.warning(
                                    "sitting: post_stay upload stalled on %s at pct=%s for %.0fs without real app TX; stopping wait",
                                    pkg,
                                    snap.get("progress_pct"),
                                    float(snap.get("stalled_s") or 0.0),
                                )
                                return True
                            return False

                        post_kw["allow_comment_drawer"] = False
                        post_kw["upload_done_fn"] = _upload_done
                        post_kw["max_wait_minutes"] = cap_min
                    post_niche = make_niche_browse(sitting.brand, spec.platform, browse_cfg.niche_skip)
                    if post_niche is not None:
                        post_kw["niche"] = post_niche
                    try:
                        engage(phone, bounded_post, **post_kw)
                    except TypeError:
                        post_kw.pop("platform", None)
                        post_kw.pop("package", None)
                        post_kw.pop("niche", None)
                        engage(phone, bounded_post, **post_kw)
                    log.info("sitting: post_stay done for %s %s", sitting.brand, spec.platform)
                except Exception as exc:  # noqa: BLE001 - post-stay failure must not erase a posted result
                    from .adb import _is_fatal_adb_guard

                    if _is_fatal_adb_guard(exc):
                        emit(result.as_event())
                        results.append(result)
                        journal.set_state(
                            sitting.job_id,
                            "needs_human"
                            if isinstance(exc, NeedsHuman)
                            else ("done" if all(r.ok for r in results) else "finished_with_failures"),
                        )
                        raise
                    log.warning("sitting: post_stay ended early (%s)", exc)
        if not dry_run and package:
            if result.outcome == FAILED:
                # Nothing was pressed for this post; free RAM/heat across ALL users (including user 0),
                # unless an earlier post in this sitting already latched/unsured this same package.
                if package not in unsure_pkgs and package not in publish_latch:
                    if _safe_force_stop(phone, package, user, unsure_pkgs=unsure_pkgs, upload_confirmed_done=True):
                        stopped_pkgs.add(package)
            elif result.outcome == POSTED and package not in unsure_pkgs:
                # Close finished POSTED apps across ALL users (including user 0 and the last post)
                # as soon as upload is confirmed done — NEVER while an upload notification is active.
                if _safe_force_stop(
                    phone,
                    package,
                    user,
                    unsure_pkgs=unsure_pkgs,
                    upload_confirmed_done=post_stay_upload_done[0],
                ):
                    stopped_pkgs.add(package)
                elif package not in unconfirmed_posted_pkgs:
                    unconfirmed_posted_pkgs.append(package)
        emit(result.as_event())
        results.append(result)

    journal.set_state(sitting.job_id, "done" if all(r.ok for r in results) else "finished_with_failures")
    if not dry_run and any(r.outcome in (POSTED, UNSURE) for r in results):
        restore_turn = [0]
        hold_targets = list(unsure_pkgs) + [
            p for p in unconfirmed_posted_pkgs if p not in unsure_pkgs and p not in stopped_pkgs
        ]

        def _restore_hold_app() -> None:
            if not hold_targets:
                return
            pkg = hold_targets[restore_turn[0] % len(hold_targets)]
            restore_turn[0] += 1
            bring_app_to_front(phone, pkg, user)
            if "tiktok" in pkg or "musically" in pkg or "trill" in pkg:
                try:
                    from .engage import escape_tiktok_live_if_needed

                    escape_tiktok_live_if_needed(phone, screen=screen)
                except Exception:  # noqa: BLE001
                    pass

        tracker = UploadProgressTracker()

        def _hold_progress() -> dict[str, object]:
            targets = hold_targets or ([last_posted_pkg] if last_posted_pkg else [])
            return tracker.sample(phone, targets, user)

        hold_outcome = hold(
            sitting, emit, vpn_ok=vpn_ok, vpn_every_s=30.0,
            restore_app=_restore_hold_app, progress=_hold_progress,
            phone=phone,
        )
        for pkg in posted_pkgs:
            if pkg in unsure_pkgs or pkg in stopped_pkgs:
                continue
            if getattr(phone, "link_dead_exceeded", lambda: False)():
                break
            if _safe_force_stop(
                phone,
                pkg,
                user,
                unsure_pkgs=unsure_pkgs,
                upload_confirmed_done=(hold_outcome == "released"),
            ):
                stopped_pkgs.add(pkg)
    return results


def _safe_force_stop(
    phone: Phone,
    package: str,
    user: int,
    *,
    unsure_pkgs: list[str] | set[str],
    upload_confirmed_done: bool = False,
) -> bool:
    """Force-stop a finished app across all users (including user 0), NEVER touching UNSURE or active uploads."""
    if not package or package in unsure_pkgs or not hasattr(phone, "force_stop"):
        return False
    if not upload_confirmed_done:
        try:
            st = read_upload_notifications(phone, package, user)
            if st.active:
                log.info("sitting: keeping %s open (user %d) while upload notification is still active", package, user)
                return False
        except Exception:  # noqa: BLE001 - fail safe: keep open if notification status is unreadable
            return False
    try:
        phone.force_stop(package, user)
        log.info("sitting: force-stopped finished app %s (user %d)", package, user)
        return True
    except Exception:  # noqa: BLE001 - best effort RAM/heat trim
        return False


def _guard_phone(phone: Phone, spec: PostSpec, inc_dir: Path, emit, *, battery=None) -> None:
    """Guard 0 between posts: a hot phone, flat battery, or dead link stops the sitting before the next post.

    The posters check the same thing before every step; this catches the phone heating up while an
    earlier post was uploading, before another app is opened. When a fresh `battery` reading was
    just taken right before this call, pass it directly to `detect_non_recoverable()` to avoid a
    duplicate `dumpsys battery`.
    """
    # Risk 6: with `skip_screen_check_between_posts` OFF (default) the focused-window challenge/checkpoint
    # check runs between posts, as on `main`. ON skips it (battery and heat only).
    check_screen = not gates.enabled("skip_screen_check_between_posts")
    found = detect_non_recoverable(phone, [], spec.platform, battery=battery, check_screen=check_screen)
    if found is None:
        health_guard = getattr(phone, "health_guard", None)
        if health_guard is not None and callable(getattr(health_guard, "check_periodic", None)):
            health_guard.check_periodic(battery=battery, allow_heal=True)
        return
    scope, kind, why = found
    if scope != "phone":   # a human wall is the poster's to find: it has the screen
        return
    bundle = save_incident(inc_dir, platform=spec.platform, step="between posts", upload_id=spec.upload_id,
                           user=None, trigger=kind, result="needs_human", reason=why, phone=phone)
    raise NonRecoverableStop(why, scope="phone", kind=kind, incident_dir=str(bundle))


def _stop_sitting(sitting: Sitting, spec: PostSpec, stop: NeedsHuman, journal: Journal, emit,
                  results: list[PostResult], vpn_ok=None, dry_run: bool = False, restore_app=None) -> None:
    """Rule 6: say it once, never re-open a pressed post, and let the unpressed ones wait.

    A post whose Press is already in the journal gets a `done` event with `unsure_after_post`, so
    ClipMaker keeps it claimed and looks for it; every post without one gets no `done` event, so
    ClipMaker puts it back on the line.
    """
    if journal.pressed(sitting.job_id, spec.upload_id):
        result = PostResult(spec.upload_id, spec.platform, UNSURE, reason=stop.why)
        emit(result.as_event())
        results.append(result)
    event = {**stop.as_event(), "brand": sitting.brand, "post": spec.upload_id, "platform": spec.platform}
    emit(event)
    stop._emitted = True   # cmd_sitting must not report it a second time
    journal.set_state(sitting.job_id, "needs_human")
    # A brand stop may leave an earlier upload running: hold the space so it can finish. A phone stop
    # (heat, flat battery) must let go at once, so the phone can cool or charge.
    if stop.scope == "brand" and not dry_run and any(r.outcome in (POSTED, UNSURE) for r in results):
        hold(sitting, emit, vpn_ok=vpn_ok, vpn_every_s=30.0, restore_app=restore_app)


def _nfp_link_probe(poster, spec, emit) -> None:
    """[NFP] Bench only: after a dry run, read the newest post's link without posting (`ROBOTAPP_NFP_LINK_PROBE=1`).

    Emits one `link_probe` event per platform: ok / url / match / seconds / error. Nothing is pressed that
    publishes; the poster's `probe_link` restarts the app and runs the real link-read path.
    """
    import json as _json
    import os as _os

    if _os.environ.get("ROBOTAPP_NFP_LINK_PROBE", "").strip() not in ("1", "true", "yes", "on"):
        return
    try:
        expected = (_json.loads(_os.environ.get("ROBOTAPP_NFP_EXPECTED", "") or "{}")).get(spec.platform)
    except ValueError:
        expected = None
    probe = getattr(poster, "probe_link", None)
    if not callable(probe):
        return
    trace_dir = _os.environ.get("ROBOTAPP_NFP_TRACE", "").strip()
    if trace_dir and getattr(poster, "screen", None) is not None:
        try:
            from .nfp.probe import _install_trace

            _install_trace(poster.screen, Path(trace_dir) / f"trace-{spec.upload_id}.txt")
        except Exception:  # noqa: BLE001 - a trace that cannot be written must not change the probe
            pass
    res = probe(expected)
    emit({"t": "link_probe", "post": spec.upload_id, "platform": spec.platform, **res})


def hold(sitting: Sitting, emit, vpn_ok=None, clock=time.monotonic, sleep=time.sleep, beat_s: float = 30.0,
         vpn_every_s: float = 60.0, restore_app=None, progress=None, max_extend_minutes: float | None = None,
         stall_grace_s: float = 120.0, stall_exit_s: float = STALLED_PROGRESS_S,
         phone: Phone | None = None, link_dead_limit_s: float = LINK_DEAD_LIMIT_S) -> str:
    """Keep the space in front until ClipMaker says every post is live, or the hold time ends.

    A space put in the background pauses its uploads (Android stops background users). The VPN is
    checked periodically meanwhile, because a dropped VPN freezes an upload just as well. While
    upload bytes or percentage keep advancing, the hold extends up to `max_extend_minutes` (P4).
    When `progress` reports a stalled upload (frozen pct + zero real app TX) or sustained inactivity
    with no active upload for `stall_exit_s`, exits early instead of burning 20+ minutes.
    If all ADB transports stay unreachable for `link_dead_limit_s` (2 minutes), stops cleanly with
    `NonRecoverableStop(scope="phone", kind="adb_lost")` without force-stopping any app.
    Returns "released", "timeout" or "off" (no hold asked for). Emits a step every ``beat_s`` with
    upload progress/bytes so a watcher sees the robot is alive.
    """
    if not sitting.release_file or sitting.hold_minutes <= 0:
        return "off"
    release = Path(sitting.release_file)
    started = clock()
    last_vpn = started
    last_moved: float | None = None
    inactive_since: float | None = None
    link_dead_since: float | None = None
    limit = sitting.hold_minutes * 60.0
    extend_min = max_extend_minutes if max_extend_minutes is not None else max(sitting.hold_minutes * 2.0, sitting.hold_minutes + 20.0)
    hard_limit = max(limit, extend_min * 60.0)
    snap: dict[str, object] = {}
    emit({"t": "step", "job": sitting.job_id, "name": "holding", "max_minutes": sitting.hold_minutes})
    log.info("hold: started for %s (max %.1f min)", sitting.brand or sitting.job_id, sitting.hold_minutes)
    while True:
        if release.exists():
            waited = round(clock() - started)
            emit({"t": "info", "name": "hold released", "waited_s": waited, **beat_fields(snap)})
            log.info("hold: released after %ds", waited)
            return "released"
        now_t = clock()
        waited = now_t - started
        if phone is not None and hasattr(phone, "online"):
            try:
                is_online = bool(phone.online())
            except Exception as exc:  # noqa: BLE001
                from .adb import _is_fatal_adb_guard

                if _is_fatal_adb_guard(exc):
                    raise
                is_online = False
            if is_online:
                link_dead_since = None
            else:
                if link_dead_since is None:
                    link_dead_since = now_t
                dead_s = max(
                    now_t - link_dead_since,
                    float(getattr(phone, "link_dead_seconds", lambda: 0.0)()),
                )
                if dead_s >= link_dead_limit_s or getattr(phone, "link_dead_exceeded", lambda: False)():
                    why = (
                        f"phone ADB link lost for {int(dead_s)} s while holding: "
                        "stopping sitting cleanly without force-stopping any app"
                    )
                    log.error("hold: %s", why)
                    stop = NonRecoverableStop(why, scope="phone", kind="adb_lost")
                    emit({**stop.as_event(), "brand": sitting.brand})
                    stop._emitted = True
                    raise stop
        if phone is not None:
            health_guard = getattr(phone, "health_guard", None)
            if health_guard is not None and callable(getattr(health_guard, "check_periodic", None)):
                health_guard.check_periodic(allow_heal=False)
        if progress is not None:
            try:
                snap = progress() or {}
            except Exception as exc:  # noqa: BLE001
                from .adb import _is_fatal_adb_guard

                if _is_fatal_adb_guard(exc):
                    raise
                snap = {}
            if snap.get("moving"):
                last_moved = now_t
            if snap.get("stalled"):
                emit({
                    "t": "warning",
                    "name": "hold timeout",
                    "reason": "upload_stalled",
                    "waited_s": round(waited),
                    **beat_fields(snap),
                })
                log.warning(
                    "hold: upload stalled (pct=%s, tx_total=%.1fKB) after %.0fs; stopping hold early",
                    snap.get("progress_pct"),
                    float(snap.get("tx_kb_total") or 0.0),
                    waited,
                )
                return "timeout"
            if snap.get("active") or snap.get("moving"):
                inactive_since = None
            else:
                if inactive_since is None:
                    inactive_since = now_t
                if stall_exit_s > 0 and (now_t - inactive_since) >= stall_exit_s and waited >= stall_exit_s:
                    emit({
                        "t": "warning",
                        "name": "hold timeout",
                        "reason": "upload_idle",
                        "waited_s": round(waited),
                        **beat_fields(snap),
                    })
                    log.warning(
                        "hold: no active upload or app TX for %.0fs (waited %.0fs); stopping hold early",
                        now_t - inactive_since,
                        waited,
                    )
                    return "timeout"
        past_deadline = sitting.must_finish_by is not None and datetime.now(WIB) >= sitting.must_finish_by
        if past_deadline:
            emit({"t": "warning", "name": "hold timeout", "reason": "must_finish_by", "waited_s": round(waited), **beat_fields(snap)})
            log.warning("hold: stopped at must_finish_by after %.0fs", waited)
            return "timeout"
        if waited >= limit:
            still_moving = bool(
                not snap.get("stalled")
                and not snap.get("sticky_100_done")
                and (
                    snap.get("moving")
                    or (last_moved is not None and (clock() - last_moved) <= stall_grace_s)
                )
            )
            if still_moving and waited < hard_limit:
                limit = min(hard_limit, waited + max(beat_s * 2.0, 120.0))
                emit({"t": "info", "name": "hold extended", "waited_s": round(waited), **beat_fields(snap)})
                log.info("hold: extended at %.0fs (next limit %.0fs)", waited, limit)
            else:
                emit({"t": "warning", "name": "hold timeout", "waited_s": round(waited), **beat_fields(snap)})
                log.warning("hold: timeout after %.0fs", waited)
                return "timeout"
        if vpn_ok is not None and clock() - last_vpn >= vpn_every_s:
            last_vpn = clock()
            if not vpn_ok():
                emit({"t": "warning", "name": "vpn down while holding", "user": sitting.user})
                log.warning("hold: vpn down in user %s", sitting.user)
            if restore_app is not None:
                try:
                    restore_app()
                except Exception as exc:  # noqa: BLE001
                    emit({"t": "warning", "name": "app restore while holding", "reason": str(exc)[:120]})
        sleep_s = beat_s
        if sitting.must_finish_by is not None:
            rem_s = (sitting.must_finish_by - datetime.now(WIB)).total_seconds()
            if rem_s <= 0:
                emit({"t": "warning", "name": "hold timeout", "reason": "must_finish_by", "waited_s": round(clock() - started), **beat_fields(snap)})
                log.warning("hold: stopped at must_finish_by after %.0fs", clock() - started)
                return "timeout"
            sleep_s = min(sleep_s, rem_s)
        sleep(sleep_s)
        waited_after = round(clock() - started)
        emit({"t": "step", "job": sitting.job_id, "name": "holding", "waited_s": waited_after, **beat_fields(snap)})
        log.info(
            "hold: waiting %ds (tx_total=%.1fKB, pct=%s)",
            waited_after,
            float(snap.get("tx_kb_total") or 0.0),
            snap.get("progress_pct"),
        )


DEFAULT_LIVE_FIRST_PRE_BROWSE = (3.0, 5.0)
DEFAULT_LIVE_PRE_BROWSE = (2.0, 4.0)
DEFAULT_LIVE_POST_STAY = (3.0, 5.0)


def ensure_live_upload_sandwich(sitting: Sitting, body: dict) -> bool:
    """Apply balanced pre-browse/post-stay defaults for live sittings if the caller omitted upload_sandwich.

    2026-12-08: an older ClipMaker background process sent sitting JSON without `upload_sandwich`,
    causing pre-browse to be silently skipped on the first app. Explicit opt-out (`"upload_sandwich": false`,
    `{"enabled": false}`, or explicit `pre_browse_minutes`) is still respected.
    """
    sandwich_raw = body.get("upload_sandwich")
    if sandwich_raw is False:
        return False
    if isinstance(sandwich_raw, dict) and sandwich_raw.get("enabled") is False:
        return False
    has_explicit = any(
        k in body
        for k in ("upload_sandwich", "pre_browse_minutes", "first_pre_browse_minutes", "post_stay_minutes")
    )
    if has_explicit:
        return False
    sitting.first_pre_browse_minutes = DEFAULT_LIVE_FIRST_PRE_BROWSE
    sitting.pre_browse_minutes = DEFAULT_LIVE_PRE_BROWSE
    sitting.post_stay_minutes = DEFAULT_LIVE_POST_STAY
    sitting.pre_browse_max_likes = 2
    sitting.post_stay_wait_upload = True
    log.warning(
        "sitting: caller omitted upload_sandwich on live job %s; applying balanced defaults "
        "(first_pre_browse=%s, pre_browse=%s, post_stay=%s)",
        sitting.job_id,
        list(DEFAULT_LIVE_FIRST_PRE_BROWSE),
        list(DEFAULT_LIVE_PRE_BROWSE),
        list(DEFAULT_LIVE_POST_STAY),
    )
    return True


def bounded_sandwich_minutes(
    requested: tuple[float, float],
    now: datetime,
    must_finish_by: datetime | None = None,
    *,
    reserve_min: float = 5.0,
) -> tuple[float, float]:
    """Bound Upload Sandwich browse minutes cleanly inside the 06:00-10:00 WIB window and `must_finish_by`."""
    lo = max(0.0, float(requested[0]))
    hi = max(lo, float(requested[1]))
    if hi <= 0:
        return (0.0, 0.0)
    local = now.astimezone(WIB) if now.tzinfo else now.replace(tzinfo=WIB)
    window_end = no_post_after(local.date())
    hard_end = window_end if not build_mode() else None
    if must_finish_by is not None:
        mfb = must_finish_by.astimezone(WIB) if must_finish_by.tzinfo else must_finish_by.replace(tzinfo=WIB)
        hard_end = mfb if hard_end is None else min(hard_end, mfb)
    if hard_end is None:
        return (lo, hi)
    avail_min = ((hard_end - local).total_seconds() / 60.0) - max(0.0, float(reserve_min))
    if avail_min <= 0.25:
        return (0.0, 0.0)
    capped_hi = min(hi, avail_min)
    capped_lo = min(lo, capped_hi)
    return (round(capped_lo, 2), round(capped_hi, 2))


def _user_of(phone: Phone) -> int:
    try:
        return phone.current_user()
    except Exception:  # noqa: BLE001 - a phone that cannot answer is the owner's
        return 0

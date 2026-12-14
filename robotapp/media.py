"""Getting the clip into the space's gallery (PLAN §6.1).

The shell cannot list another user's storage while that user is stopped, so the space must be running. Then:
`adb push` into `/storage/emulated/N/DCIM/Robot/`, and ask the media scanner to index it. A fresh name and
today's time make it the newest video in the gallery, which is what the post flows pick.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import random
import re
import shutil
import subprocess
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone as dt_tz
from pathlib import Path

from .adb import Phone, batch_shell
from .window import WIB

log = logging.getLogger("robotapp")

ROBOT_FOLDER = "DCIM/Camera"
LEGACY_ROBOT_FOLDER = "DCIM/Robot"
STAGED_MANIFEST = Path(__file__).resolve().parent.parent / "data" / "staged_media.json"
DEFAULT_SANITIZED_CACHE = Path(__file__).resolve().parent.parent / "data" / "sanitized_cache"
SANITIZE_CACHE_TTL_S = 6 * 3600
# 2026-12-14: a 56 s 1080x1920 60 fps clip (yuvj420p, so no remux) re-encoded at the default x264 preset ran past
# 300 s on a busy laptop, and two ffmpeg runs for the same clip wrote the same temp file. Fix: fast presets, one run
# per clip (lock), a unique temp file, a slower retry, and a push that never dies on a failed sanitize.
SANITIZE_ATTEMPTS: tuple[tuple[str, int], ...] = (("veryfast", 300), ("ultrafast", 600))
_SANITIZE_LOCKS: dict[str, threading.Lock] = {}
_SANITIZE_LOCKS_GUARD = threading.Lock()


def _sanitize_lock(key: str) -> threading.Lock:
    with _SANITIZE_LOCKS_GUARD:
        return _SANITIZE_LOCKS.setdefault(key, threading.Lock())
MIN_SANITIZE_BYTES = 1024  # tiny synthetic test blobs skip ffmpeg in push_video; call sanitize_video_for_upload directly to test
VIDEO_SUFFIXES = frozenset({".mp4", ".mov", ".m4v", ".mkv", ".webm"})


def _load_staged(manifest: Path = STAGED_MANIFEST) -> dict[str, list[str]]:
    try:
        if manifest.exists():
            data = json.loads(manifest.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return {str(k): [str(v) for v in vals] for k, vals in data.items() if isinstance(vals, list)}
    except Exception:  # noqa: BLE001
        pass
    return {}


def _record_staged(user_id: int, filename: str, manifest: Path = STAGED_MANIFEST) -> None:
    if not filename or not re.fullmatch(r"[A-Za-z0-9._-]+", filename):
        return
    try:
        data = _load_staged(manifest)
        key = str(user_id)
        names = [n for n in data.get(key, []) if n != filename]
        names.append(filename)
        data[key] = names[-40:]
        manifest.parent.mkdir(parents=True, exist_ok=True)
        manifest.write_text(json.dumps(data, indent=1), encoding="utf-8")
    except Exception:  # noqa: BLE001 - manifest tracking must never block uploads
        pass


def _clear_staged(user_id: int, manifest: Path = STAGED_MANIFEST) -> list[str]:
    data = _load_staged(manifest)
    key = str(user_id)
    names = list(data.pop(key, []))
    try:
        if manifest.exists():
            manifest.write_text(json.dumps(data, indent=1), encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass
    return names


def media_store(user_id: int) -> str:
    return f"/storage/emulated/{user_id}"


_RUNNABLE_CACHE: dict[str, bool] = {}


def _is_runnable(exe: str) -> bool:
    """Return True if `exe -version` exits 0 (avoids Windows 0xC0000142 DLL init failures on WinGet shims)."""
    cached = _RUNNABLE_CACHE.get(exe)
    if cached is not None:
        return cached
    try:
        done = subprocess.run([exe, "-version"], capture_output=True, timeout=10)
        ok = done.returncode == 0
    except OSError:
        ok = False
    _RUNNABLE_CACHE[exe] = ok
    return ok


def find_ffprobe() -> str | None:
    """ffprobe from env, PATH, or ClipMaker's Remotion copy (skipping binaries that fail to launch)."""
    known = Path(r"C:\Users\child\PROJECTS\ClipMaker\renderer\node_modules\@remotion\compositor-win32-x64-msvc\ffprobe.exe")
    candidates = [
        os.environ.get("FFPROBE"),
        os.environ.get("ROBOTAPP_FFPROBE"),
        shutil.which("ffprobe"),
        str(known) if known.exists() else None,
    ]
    for candidate in candidates:
        if candidate and Path(candidate).exists() and _is_runnable(candidate):
            return candidate
    return None


def find_ffmpeg() -> str | None:
    """ffmpeg from env, PATH, or ClipMaker's Remotion copy (skipping binaries that fail to launch)."""
    known = Path(r"C:\Users\child\PROJECTS\ClipMaker\renderer\node_modules\@remotion\compositor-win32-x64-msvc\ffmpeg.exe")
    candidates = [
        os.environ.get("FFMPEG"),
        os.environ.get("ROBOTAPP_FFMPEG"),
        shutil.which("ffmpeg"),
        str(known) if known.exists() else None,
    ]
    for candidate in candidates:
        if candidate and Path(candidate).exists() and _is_runnable(candidate):
            return candidate
    return None


def probe_video_streams(path: Path) -> dict[str, object]:
    """Read video/audio codec, pixel format, and dimensions via ffprobe."""
    ffprobe = find_ffprobe()
    if not ffprobe or not path.exists():
        return {}
    try:
        done = subprocess.run(
            [
                ffprobe,
                "-v",
                "error",
                "-show_entries",
                "stream=codec_type,codec_name,pix_fmt,width,height,r_frame_rate",
                "-show_entries",
                "format=duration:format_tags",
                "-of",
                "json",
                str(path),
            ],
            capture_output=True,
            timeout=30,
            check=True,
        )
        raw = json.loads(done.stdout.decode("utf-8", "replace"))
    except (subprocess.SubprocessError, ValueError, OSError):
        return {}
    streams = raw.get("streams") or []
    v = next((s for s in streams if s.get("codec_type") == "video"), None)
    a = next((s for s in streams if s.get("codec_type") == "audio"), None)
    fmt = raw.get("format") or {}
    return {
        "video_codec": (v or {}).get("codec_name") or "",
        "pix_fmt": (v or {}).get("pix_fmt") or "",
        "width": int((v or {}).get("width") or 0),
        "height": int((v or {}).get("height") or 0),
        "audio_codec": (a or {}).get("codec_name") or "",
        "has_audio": a is not None,
        "duration": float(fmt["duration"]) if fmt.get("duration") else None,
        "format_tags": fmt.get("tags") or {},
    }


def fresh_utc_creation_time(now_utc: datetime | None = None, *, offset_minutes: int | None = None) -> str:
    """Return a plausible fresh UTC MP4 creation_time (5-15 min prior to now)."""
    base = now_utc or datetime.now(dt_tz.utc)
    if base.tzinfo is None:
        base = base.replace(tzinfo=dt_tz.utc)
    else:
        base = base.astimezone(dt_tz.utc)
    mins = offset_minutes if offset_minutes is not None else random.randint(5, 15)
    secs = 0 if offset_minutes is not None else random.randint(0, 59)
    ts = base - timedelta(minutes=mins, seconds=secs)
    return ts.strftime("%Y-%m-%dT%H:%M:%S.000000Z")


def _file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def build_sanitize_ffmpeg_cmd(
    ffmpeg: str,
    src: Path,
    dst: Path,
    *,
    creation_time: str,
    can_remux: bool,
    has_audio: bool,
    strip_sei: bool = True,
    preset: str = "veryfast",
) -> list[str]:
    """Construct the bitexact anti-fingerprint FFmpeg command for Android/social upload."""
    cmd = [ffmpeg, "-y", "-v", "error", "-i", str(src)]
    if can_remux:
        cmd.extend(["-c:v", "copy"])
        if has_audio:
            cmd.extend(["-c:a", "copy"])
    else:
        cmd.extend([
            "-c:v",
            "libx264",
            "-preset",
            preset,
            "-pix_fmt",
            "yuv420p",
            "-vf",
            "scale=trunc(iw/2)*2:trunc(ih/2)*2",
        ])
        if has_audio:
            cmd.extend(["-c:a", "aac", "-ar", "48000"])
    if strip_sei:
        cmd.extend(["-bsf:v", "filter_units=remove_types=6"])
    cmd.extend([
        "-map_metadata",
        "-1",
        "-fflags",
        "+bitexact",
        "-flags:v",
        "+bitexact",
        "-flags:a",
        "+bitexact",
        "-brand",
        "mp42",
        "-metadata",
        f"creation_time={creation_time}",
        "-metadata:s:v:0",
        "handler_name=VideoHandle",
    ])
    if has_audio:
        cmd.extend(["-metadata:s:a:0", "handler_name=SoundHandle"])
    cmd.extend(["-movflags", "+faststart", str(dst)])
    return cmd


def sanitize_video_for_upload(
    local: Path,
    *,
    cache_dir: Path | None = None,
    now_utc: datetime | None = None,
    force: bool = False,
) -> Path:
    """Strip Lavf/x264 SEI fingerprints, set bitexact flags + fresh UTC creation_time, and cache output.

    Uses fast stream-copy remux when already H.264 `yuv420p` with even dimensions and AAC/no audio;
    re-encodes only when necessary. Results are cached by SHA-256 so clips are never double-encoded.
    """
    if not local.exists():
        raise FileNotFoundError(f"clip not found: {local}")
    ffmpeg = find_ffmpeg()
    if not ffmpeg:
        log.warning("ffmpeg not found: pushing %s without metadata sanitization", local.name)
        return local

    out_dir = cache_dir or DEFAULT_SANITIZED_CACHE
    out_dir.mkdir(parents=True, exist_ok=True)
    digest = _file_sha256(local)
    cached = out_dir / f"{local.stem}_{digest[:16]}.mp4"
    if not force and cached.exists() and cached.stat().st_size > 0:
        age_s = time.time() - cached.stat().st_mtime
        if 0 <= age_s <= SANITIZE_CACHE_TTL_S:
            return cached

    info = probe_video_streams(local)
    vcodec = str(info.get("video_codec") or "").lower()
    pix_fmt = str(info.get("pix_fmt") or "").lower()
    width = int(info.get("width") or 0)
    height = int(info.get("height") or 0)
    acodec = str(info.get("audio_codec") or "").lower()
    has_audio = bool(info.get("has_audio", False))
    can_remux = (
        vcodec == "h264"
        and pix_fmt == "yuv420p"
        and width > 0
        and height > 0
        and width % 2 == 0
        and height % 2 == 0
        and (not has_audio or acodec == "aac")
    )
    creation_time = fresh_utc_creation_time(now_utc)
    # One ffmpeg per clip: the sitting's background prep and push_video can ask for the same clip at once.
    with _sanitize_lock(str(cached)):
        if not force and cached.exists() and cached.stat().st_size > 0:
            return cached  # the other caller finished it while this one waited
        last_err = ""
        for preset, limit_s in SANITIZE_ATTEMPTS:
            tmp_out = out_dir / f".{cached.stem}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp.mp4"
            try:
                for strip_sei in (True, False):
                    cmd = build_sanitize_ffmpeg_cmd(
                        ffmpeg,
                        local,
                        tmp_out,
                        creation_time=creation_time,
                        can_remux=can_remux,
                        has_audio=has_audio,
                        strip_sei=strip_sei,
                        preset=preset,
                    )
                    done = subprocess.run(cmd, capture_output=True, timeout=limit_s)
                    err = done.stderr.decode("utf-8", "replace")
                    if done.returncode == 0:
                        tmp_out.replace(cached)
                        return cached
                    last_err = f"ffmpeg sanitize failed ({done.returncode}): {err.strip()[:240]}"
                    if not (strip_sei and ("filter_units" in err or "Bitstream filter" in err)):
                        break
                raise RuntimeError(last_err)
            except subprocess.TimeoutExpired:
                last_err = f"ffmpeg sanitize timed out after {limit_s} s at preset {preset}"
                log.warning("%s for %s; trying the next attempt", last_err, local.name)
            finally:
                if tmp_out.exists():
                    try:
                        tmp_out.unlink()
                    except OSError:
                        pass
        raise RuntimeError(last_err or "ffmpeg sanitize failed")


def android_sdk_version(phone: Phone) -> int:
    """Read Android API level (`ro.build.version.sdk`), cached per phone, defaulting to 33."""
    cached = getattr(phone, "_cached_sdk_version", None)
    if isinstance(cached, int):
        return cached
    try:
        raw = (phone.prop("ro.build.version.sdk") or "").strip()
        if raw.isdigit():
            val = int(raw)
            try:
                setattr(phone, "_cached_sdk_version", val)
            except Exception:  # noqa: BLE001
                pass
            return val
    except Exception:  # noqa: BLE001
        pass
    return 33


def _cache_media_uri(phone: Phone, user_id: int, remote: str, uri: str) -> None:
    if not uri or not remote:
        return
    try:
        cache = getattr(phone, "_recent_media_uris", None)
        if cache is None:
            cache = {}
            setattr(phone, "_recent_media_uris", cache)
        cache[(int(user_id), remote)] = (uri, time.monotonic())
    except Exception:  # noqa: BLE001
        pass


def _get_cached_media_uri(phone: Phone, user_id: int, remote: str, max_age_s: float = 120.0) -> str | None:
    cache = getattr(phone, "_recent_media_uris", None)
    if not isinstance(cache, dict):
        return None
    entry = cache.get((int(user_id), remote))
    if not entry:
        return None
    uri, ts = entry
    return uri if time.monotonic() - ts <= max_age_s else None


def _clear_cached_media_uris(phone: Phone, user_id: int) -> None:
    cache = getattr(phone, "_recent_media_uris", None)
    if isinstance(cache, dict):
        for k in [k for k in cache if k[0] == int(user_id)]:
            cache.pop(k, None)


def scan_media_volume(phone: Phone, user_id: int, remote_path: str | None = None) -> str:
    """Trigger Android 13 MediaProvider `scan_volume`, falling back to MediaScanner ONLY on API < 30."""
    sdk = android_sdk_version(phone)
    if sdk < 30 and remote_path:
        return phone.shell(
            f"am broadcast --user {user_id} -a android.intent.action.MEDIA_SCANNER_SCAN_FILE "
            f"-d file://{remote_path}",
            timeout=15,
        ).strip()
    try:
        return phone.shell(
            f"content call --user {user_id} --method scan_volume --uri content://media --arg external_primary",
            timeout=20,
        ).strip()
    except Exception:  # noqa: BLE001 - older `content` binary on user 0 may omit --user
        if user_id == 0:
            return phone.shell(
                "content call --method scan_volume --uri content://media --arg external_primary",
                timeout=20,
            ).strip()
        raise


def assert_media_indexed(
    phone: Phone,
    user_id: int,
    remote_name: str,
    *,
    remote_path: str | None = None,
    timeout_s: float = 15.0,
    sleep=time.sleep,
) -> str:
    """Verify `remote_name` appears in MediaProvider via `content query` so apps never open an empty gallery."""
    query = (
        f"content query --user {user_id} --uri content://media/external/video/media "
        f"--projection _id:_display_name:date_added --where \"_display_name='{remote_name}'\""
    )
    deadline = time.monotonic() + max(0.0, float(timeout_s))
    rescanned = False
    while True:
        try:
            out = phone.shell(query, timeout=15) or ""
        except Exception:  # noqa: BLE001
            out = ""
        for line in out.splitlines():
            id_m = re.search(r"\b_id=(\d+)\b", line)
            if not id_m:
                continue
            name_m = re.search(r"\b_display_name=([^,\r\n]+)", line)
            if name_m is None or name_m.group(1).strip() == remote_name:
                return f"content://media/external/video/media/{id_m.group(1)}"
        if time.monotonic() >= deadline:
            break
        if not rescanned:
            rescanned = True
            try:
                scan_media_volume(phone, user_id, remote_path)
            except Exception:  # noqa: BLE001
                pass
        sleep(1.0)
    raise RuntimeError(
        f"pushed clip {remote_name!r} was not indexed by MediaProvider in user {user_id}: refusing to open empty gallery"
    )


def video_length(path: Path) -> float | None:
    """Length in seconds, from ffprobe when it is on the laptop. None when unknown."""
    ffprobe = find_ffprobe()
    if not ffprobe:
        return None
    try:
        done = subprocess.run(
            [ffprobe, "-v", "error", "-show_entries", "format=duration", "-of", "json", str(path)],
            capture_output=True,
            timeout=30,
            check=True,
        )
        return float(json.loads(done.stdout.decode("utf-8"))["format"]["duration"])
    except (subprocess.SubprocessError, ValueError, KeyError):
        return None


def push_video(
    phone: Phone,
    local: Path,
    user_id: int,
    name: str | None = None,
    *,
    sanitize: bool = True,
    verify_indexed: bool = True,
) -> str:
    """Sanitize and copy the clip into `/storage/emulated/<uid>/DCIM/Camera/VID_*.mp4`, scan, and assert index.

    User 0 uses `adb push` into `DCIM/Camera/`. Secondary Spaces (10/11/12) stage into `DCIM/Camera/`
    via `/data/local/tmp` + `content insert`/`content write` (avoiding SELinux refusal and Chrome),
    followed by Android 13 `scan_volume` and a `content query` verification assert.
    """
    if not local.exists():
        raise FileNotFoundError(f"clip not found: {local}")
    source = local
    if sanitize and local.suffix.lower() in VIDEO_SUFFIXES and local.stat().st_size >= MIN_SANITIZE_BYTES:
        try:
            source = sanitize_video_for_upload(local)
        except (RuntimeError, subprocess.SubprocessError, OSError) as exc:
            # Self-healing: a failed or slow sanitize must never kill the sitting (2026-12-14: 2 crashes, 40 min lost).
            # The clip is already a robot render; push it as it is and say so in the log.
            log.warning("sanitize failed for %s (%s): pushing the clip without metadata sanitization", local.name, exc)
            source = local

    stamp = datetime.now(WIB).strftime("%Y%m%d_%H%M%S")
    remote_name = name or f"VID_{stamp}.mp4"

    if user_id != 0:
        # 2026-12-11: on a slow Wi-Fi link the first MediaStore try failed in silence and the browser fallback
        # (slower) timed out too. A second MediaStore try comes before the browser.
        # Only a quick failure (a glitch) earns the second try: a slow one means a slow link, and a second try
        # over it would only eat the brand's time budget before the browser fallback.
        for attempt in (1, 2):
            began = time.monotonic()
            staged = _push_via_mediastore(phone, source, user_id, remote_name)
            if staged:
                _record_staged(user_id, remote_name)
                return staged
            took = time.monotonic() - began
            log.warning("MediaStore staging try %d of 2 failed for space %d after %.0fs", attempt, user_id, took)
            if took > MEDIASTORE_RETRY_MAX_S:
                break
        remote = _push_via_browser(phone, source, user_id, remote_name)
        _record_staged(user_id, remote_name)
        return remote

    remote_dir = f"{media_store(user_id)}/{ROBOT_FOLDER}"
    remote = f"{remote_dir}/{remote_name}"
    phone.shell(f"mkdir -p {remote_dir}")
    phone.push(source, remote)
    _record_staged(user_id, remote_name)
    # `adb push` keeps the laptop file's date; the gallery sorts by date, so make it "just now".
    sdk = android_sdk_version(phone)
    scan_cmd = (
        f"am broadcast --user {user_id} -a android.intent.action.MEDIA_SCANNER_SCAN_FILE -d file://{remote}"
        if sdk < 30
        else f"content call --user {user_id} --method scan_volume --uri content://media --arg external_primary"
    )
    query_cmd = (
        f"content query --user {user_id} --uri content://media/external/video/media "
        f"--projection _id:_display_name:date_added --where \"_display_name='{remote_name}'\""
    )
    batched = batch_shell(phone, [f"touch {remote}", scan_cmd, query_cmd], timeout=25) if verify_indexed else None
    if batched is not None:
        for line in batched[2].splitlines():
            id_m = re.search(r"\b_id=(\d+)\b", line)
            if not id_m:
                continue
            name_m = re.search(r"\b_display_name=([^,\r\n]+)", line)
            if name_m is None or name_m.group(1).strip() == remote_name:
                _cache_media_uri(phone, user_id, remote, f"content://media/external/video/media/{id_m.group(1)}")
                return remote
        uri = assert_media_indexed(phone, user_id, remote_name, remote_path=remote)
        _cache_media_uri(phone, user_id, remote, uri)
        return remote
    try:
        phone.shell(f"touch {remote}", timeout=15)
    except Exception:  # noqa: BLE001 - the name already carries today's time
        pass
    try:
        scan_media_volume(phone, user_id, remote)
    except Exception:  # noqa: BLE001 - scan_volume is retried in assert_media_indexed if needed
        pass
    if verify_indexed:
        uri = assert_media_indexed(phone, user_id, remote_name, remote_path=remote)
        _cache_media_uri(phone, user_id, remote, uri)
    return remote


MEDIASTORE_RETRY_MAX_S = 120.0   # a first MediaStore try that failed faster than this gets one more try


def _push_via_mediastore(phone: Phone, local: Path, user_id: int, remote_name: str) -> str | None:
    """Stage a clip into a secondary space's `DCIM/Camera/` via `/data/local/tmp` + `content write`."""
    return _stage_via_mediastore(
        phone,
        local,
        user_id,
        remote_name,
        collection="video",
        mime="video/mp4",
        rel_dir=ROBOT_FOLDER,
        check_duration=True,
    )


def _stage_via_mediastore(
    phone: Phone,
    local: Path,
    user_id: int,
    remote_name: str,
    *,
    collection: str,
    mime: str,
    rel_dir: str,
    check_duration: bool,
) -> str | None:
    """Stage a media file into a secondary space via `/data/local/tmp` + `content write`."""
    if not re.fullmatch(r"[A-Za-z0-9._-]+", remote_name):
        return None
    dest = f"/storage/emulated/{user_id}/{rel_dir}/{remote_name}"
    media_uri = f"content://media/external/{collection}/media"
    try:
        insert_cmd = (
            f"content insert --user {user_id} --uri {media_uri} "
            f"--bind _display_name:s:{remote_name} "
            f"--bind mime_type:s:{mime} "
            f"--bind relative_path:s:{rel_dir}/"
        )
        query_id_cmd = (
            f"content query --user {user_id} --uri {media_uri} "
            f"--projection _id --where \"_display_name='{remote_name}'\""
        )
        batched_init = batch_shell(phone, [insert_cmd, query_id_cmd], timeout=25)
        if batched_init is not None:
            out = batched_init[1]
        else:
            phone.shell(insert_cmd, timeout=20)
            out = phone.shell(query_id_cmd, timeout=15)
    except Exception as exc:  # noqa: BLE001 - fall back to browser download if MediaStore insert/query fails
        log.warning("MediaStore insert/query failed for %s in space %d: %s", remote_name, user_id, exc)
        return None
    ids = re.findall(r"\b_id=(\d+)\b", out)
    if not ids:
        log.warning("MediaStore insert gave no row for %s in space %d", remote_name, user_id)
        return None
    uri = f"{media_uri}/{ids[-1]}"

    tmp_remote = f"/data/local/tmp/{remote_name}"
    ok = False
    removed_tmp = False
    proj = "_id:_size:duration" if check_duration else "_id:_size"
    try:
        phone.push(local, tmp_remote)
        now_s = int(time.time())
        sdk = android_sdk_version(phone)
        scan_cmd = (
            f"am broadcast --user {user_id} -a android.intent.action.MEDIA_SCANNER_SCAN_FILE -d file://{dest}"
            if sdk < 30
            else f"content call --user {user_id} --method scan_volume --uri content://media --arg external_primary"
        )
        meta_cmd = f"content query --user {user_id} --uri {uri} --projection {proj}"
        expected_size = local.stat().st_size
        batched_write = batch_shell(
            phone,
            [
                f"content write --user {user_id} --uri {uri} < {tmp_remote}",
                f"content update --user {user_id} --uri {uri} --bind date_modified:i:{now_s}",
                scan_cmd,
                f"rm -f {tmp_remote}",
                meta_cmd,
            ],
            # The write alone gets 300 s (main a26b6cb, slow Wi-Fi link); the rest of the batch needs ~30 s.
            timeout=330,
        )
        if batched_write is not None:
            removed_tmp = True
            meta = batched_write[4]
            size_m = re.search(r"\b_size=(\d+)\b", meta)
            dur_ok = (not check_duration) or bool((dur_m := re.search(r"\bduration=(\d+)\b", meta)) and int(dur_m.group(1)) > 0)
            if size_m and int(size_m.group(1)) == expected_size and dur_ok:
                ok = True
                if collection == "video":
                    _cache_media_uri(phone, user_id, dest, uri)
                return dest
        else:
            phone.shell(f"content write --user {user_id} --uri {uri} < {tmp_remote}", timeout=300)
            try:
                phone.shell(f"content update --user {user_id} --uri {uri} --bind date_modified:i:{now_s}", timeout=15)
            except Exception:  # noqa: BLE001 - write already refreshed the entry on most builds
                pass
            try:
                scan_media_volume(phone, user_id, dest)
            except Exception:  # noqa: BLE001 - the scan is a nudge, not a requirement
                pass
        deadline = time.monotonic() + 15.0
        delay = 0.25
        for _ in range(15):
            meta = phone.shell(meta_cmd, timeout=15)
            size_m = re.search(r"\b_size=(\d+)\b", meta)
            dur_ok = (not check_duration) or bool((dur_m := re.search(r"\bduration=(\d+)\b", meta)) and int(dur_m.group(1)) > 0)
            if size_m and int(size_m.group(1)) == expected_size and dur_ok:
                ok = True
                if collection == "video":
                    _cache_media_uri(phone, user_id, dest, uri)
                return dest
            if time.monotonic() >= deadline:
                break
            time.sleep(delay)
            delay = min(1.0, delay * 1.6)
    except Exception as exc:  # noqa: BLE001 - clean up partial MediaStore row and fall back if applicable
        log.warning("MediaStore staging of %s in space %d failed: %s", remote_name, user_id, exc)
    finally:
        if not removed_tmp:
            try:
                phone.shell(f"rm -f {tmp_remote}", timeout=15)
            except Exception:  # noqa: BLE001
                pass
        if not ok:
            try:
                phone.shell(f"content delete --user {user_id} --uri {uri}", timeout=15)
            except Exception:  # noqa: BLE001
                pass
    return None


def push_image(phone: Phone, local: Path, user_id: int, name: str | None = None) -> str:
    """Copy a PNG/JPEG avatar or banner into the user's Pictures gallery and index it."""
    if not local.exists():
        raise FileNotFoundError(f"image not found: {local}")
    ext = local.suffix.lower() if local.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp") else ".png"
    stamp = datetime.now(WIB).strftime("%Y%m%d_%H%M%S")
    remote_name = name or f"IMG_{stamp}{ext}"
    mime = "image/jpeg" if ext in (".jpg", ".jpeg") else ("image/webp" if ext == ".webp" else "image/png")

    if user_id != 0:
        # Same rule as push_video (2026-12-11): a quick failure gets one more try; a slow one means a slow link.
        for attempt in (1, 2):
            began = time.monotonic()
            staged = _stage_via_mediastore(
                phone,
                local,
                user_id,
                remote_name,
                collection="images",
                mime=mime,
                rel_dir="Pictures",
                check_duration=False,
            )
            if staged:
                return staged
            took = time.monotonic() - began
            log.warning("MediaStore image staging try %d of 2 failed for space %d after %.0fs", attempt, user_id, took)
            if took > MEDIASTORE_RETRY_MAX_S:
                break
        raise RuntimeError(f"could not stage image {local.name} into space {user_id} Pictures")

    remote_dir = f"{media_store(user_id)}/Pictures"
    phone.shell(f"mkdir -p {remote_dir}", timeout=15)
    remote = f"{remote_dir}/{remote_name}"
    phone.push(local, remote)
    try:
        phone.shell(f"touch {remote}", timeout=15)
    except Exception:  # noqa: BLE001
        pass
    try:
        scan_media_volume(phone, user_id, remote)
    except Exception:  # noqa: BLE001
        pass
    return remote


def _serve_file(path: Path, filename: str = "", seconds: float = 180.0, host_ip: str = ""):
    """Serve one file over HTTP with Content-Disposition: attachment, so Chrome saves it rather than plays it.

    ``filename`` is the name the browser saves it under - it must be the robot's name, because the
    media store is then searched by it (Chrome would otherwise keep the laptop's file name, and the
    robot looked for its own: the download worked and the lookup failed, 2026-11-20).
    """
    import contextlib
    import http.server
    import threading
    import urllib.parse

    saved_as = filename or path.name

    @contextlib.contextmanager
    def serve():
        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802 - http.server naming
                body = path.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", "video/mp4")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Content-Disposition", f'attachment; filename="{saved_as}"')
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args) -> None:  # never log paths
                pass

        server = http.server.ThreadingHTTPServer(("0.0.0.0", 0), Handler)
        server.timeout = seconds
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            host = host_ip or _lan_ip()
            yield f"http://{host}:{server.server_address[1]}/{urllib.parse.quote(saved_as)}"
        finally:
            server.shutdown()
            server.server_close()

    return serve()


def _lan_ip() -> str:
    """The laptop's address on the same network as the phone."""
    import socket

    try:
        probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        probe.connect(("192.168.1.1", 80))
        return probe.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        try:
            probe.close()
        except Exception:  # noqa: BLE001
            pass


def _push_via_browser(phone: Phone, local: Path, user_id: int, remote_name: str, wait_s: float = 420.0) -> str:
    """Chrome in the space downloads the clip, then the space's media store indexes it.

    The file is served on a laptop port and reached through `adb reverse` (device loopback). A LAN
    address would travel through the space's VPN, and the proxy cannot reach 192.168.x.x. A 1080p
    clip is ~100 MB and the space's download runs at about 1 MB/s, so the wait is minutes (120 s
    was too short: the download was still going when the robot gave up, 2026-11-20).
    """
    download = f"/storage/emulated/{user_id}/Download/{remote_name}"
    if find_media_uri(phone, user_id, download):
        return download                      # a previous attempt already delivered it
    intent = f"am start --user {user_id} -a android.intent.action.VIEW -d '{{url}}' -p com.android.chrome"
    with _serve_file(local, filename=remote_name) as url:
        port = int(url.rsplit(":", 1)[1].split("/")[0])
        try:
            phone.reverse_port(port, port)
            url = f"http://127.0.0.1:{port}/{remote_name}"
        except Exception:  # noqa: BLE001 - a phone without reverse still tries the LAN address
            pass
        phone.shell(intent.format(url=url), timeout=30)
        # Chrome writes the download itself; the media store picks it up (or a scan makes it).
        # Measured 2026-11-21: Chrome sometimes sits on a stale tab and never starts a download at all,
        # while the same URL works when it is opened again - so the intent is repeated once, halfway.
        start = time.monotonic()
        deadline = start + wait_s
        retried = False
        while time.monotonic() < deadline:
            time.sleep(5.0)
            if find_media_uri(phone, user_id, download):
                return download
            if not retried and time.monotonic() - start > wait_s / 2:
                retried = True
                phone.shell(intent.format(url=url), timeout=30)
            try:
                scan_media_volume(phone, user_id, download)
            except Exception:  # noqa: BLE001 - the scan is a nudge, not a requirement
                pass
    raise FileNotFoundError(f"the clip never reached the space's Downloads: {download}")


def find_media_uri(phone: Phone, user_id: int, remote: str, *, use_cache: bool = True) -> str | None:
    """The MediaStore URI of a pushed clip, for a share intent.

    A `file://` URI is refused by apps targeting Android N+, so the robot hands TikTok a `content://` one.
    Chrome adds ` (1)` when reusing a filename in Downloads, so match both exact and numbered copies.
    """
    if use_cache:
        cached = _get_cached_media_uri(phone, user_id, remote)
        if cached:
            return cached
    p = Path(remote)
    name = p.name
    stem, suffix = p.stem, p.suffix
    query = (
        f"content query --user {user_id} --uri content://media/external/video/media "
        f"--projection _id:_display_name --where \"_display_name='{name}' OR _display_name LIKE '{stem} (%){suffix}'\""
    )
    try:
        out = phone.shell(query, timeout=30)
    except Exception:  # noqa: BLE001 - the caller falls back to the gallery path
        return None
    dup_re = re.compile(rf"^{re.escape(stem)} \(\d+\){re.escape(suffix)}$")
    exact: list[str] = []
    dups: list[str] = []
    fallback: list[str] = []
    for line in out.splitlines():
        id_m = re.search(r"\b_id=(\d+)\b", line)
        if not id_m:
            continue
        uri = f"content://media/external/video/media/{id_m.group(1)}"
        name_m = re.search(r"\b_display_name=([^,\r\n]+)", line)
        if not name_m:
            fallback.append(uri)
            continue
        found = name_m.group(1).strip()
        if found == name:
            exact.append(uri)
        elif dup_re.match(found):
            dups.append(uri)
    picked = exact or dups or fallback
    return picked[-1] if picked else None


def gallery_has(phone: Phone, user_id: int, remote: str) -> bool:
    """The media store's own view, not just the file: the post flow needs the gallery to see it."""
    try:
        out = phone.shell(
            "content query --user {u} --uri content://media/external/video/media "
            "--projection _display_name --where \"_data LIKE '%{n}%'\"".format(u=user_id, n=Path(remote).name)
        )
    except Exception:  # noqa: BLE001 - the query is a check, not a requirement
        return False
    return "Row:" in out


def prune_robot_videos(phone: Phone, user_id: int) -> None:
    """Remove only clips RobotApp previously staged (plus legacy `robot-*.mp4`) so stale durations never sit atop Recents."""
    _clear_cached_media_uris(phone, user_id)
    tracked = _clear_staged(user_id)
    valid_tracked = [f for f in tracked if re.fullmatch(r"[A-Za-z0-9._-]+", f)]
    clauses = ["_display_name LIKE 'robot-%.mp4'"] + [f"_display_name='{f}'" for f in valid_tracked]
    del_cmd = f"content delete --user {user_id} --uri content://media/external/video/media --where \"{' OR '.join(clauses)}\""
    if user_id == 0:
        rm_targets = [f"{media_store(0)}/{LEGACY_ROBOT_FOLDER}/robot-*.mp4"] + [
            f"{media_store(0)}/{ROBOT_FOLDER}/{f}" for f in valid_tracked
        ]
        if batch_shell(phone, ["rm -f " + " ".join(rm_targets), del_cmd], timeout=20) is not None:
            return
        for target in rm_targets:
            try:
                phone.shell(f"rm -f {target}", timeout=15)
            except Exception:  # noqa: BLE001 - best effort; MediaStore delete follows
                pass
    try:
        phone.shell(del_cmd, timeout=20)
    except Exception:  # noqa: BLE001 - gallery duration matching also guards against older clips
        pass

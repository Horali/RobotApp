"""Getting the clip into the space's gallery (PLAN §6.1).

The shell cannot list another user's storage while that user is stopped, so the space must be running. Then:
`adb push` into `/storage/emulated/N/DCIM/Robot/`, and ask the media scanner to index it. A fresh name and
today's time make it the newest video in the gallery, which is what the post flows pick.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import time
from datetime import datetime
from pathlib import Path

from .adb import Phone
from .window import WIB

ROBOT_FOLDER = "DCIM/Camera"
LEGACY_ROBOT_FOLDER = "DCIM/Robot"
STAGED_MANIFEST = Path(__file__).resolve().parent.parent / "data" / "staged_media.json"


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


def find_ffprobe() -> str | None:
    """ffprobe from PATH, from FFPROBE in the environment, or ClipMaker's Remotion copy (this laptop)."""
    import os

    for candidate in (os.environ.get("FFPROBE"), os.environ.get("ROBOTAPP_FFPROBE")):
        if candidate and Path(candidate).exists():
            return candidate
    found = shutil.which("ffprobe")
    if found:
        return found
    known = Path(r"C:\Users\child\PROJECTS\ClipMaker\renderer\node_modules\@remotion\compositor-win32-x64-msvc\ffprobe.exe")
    return str(known) if known.exists() else None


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


def push_video(phone: Phone, local: Path, user_id: int, name: str | None = None) -> str:
    """Copy the clip into the space's gallery and index it. Returns the remote path.

    The owner user is an ordinary `adb push`. **A secondary user is not**: SELinux lets the adb
    shell write `/storage/emulated/0` but refuses `/storage/emulated/11` ("Permission denied",
    measured 2026-11-20 - step 1 only ever pushed into user 0, so this never showed). The way in is
    the space's own browser: the laptop serves the file, Chrome in that user downloads it into that
    user's Downloads (its own storage), and the space's media store indexes it.
    """
    if not local.exists():
        raise FileNotFoundError(f"clip not found: {local}")
    stamp = datetime.now(WIB).strftime("%Y%m%d_%H%M%S")
    remote_name = name or f"VID_{stamp}.mp4"

    if user_id != 0:
        staged = _push_via_mediastore(phone, local, user_id, remote_name)
        if staged:
            _record_staged(user_id, remote_name)
            return staged
        remote = _push_via_browser(phone, local, user_id, remote_name)
        _record_staged(user_id, remote_name)
        return remote

    remote_dir = f"{media_store(user_id)}/{ROBOT_FOLDER}"
    phone.shell(f"mkdir -p {remote_dir}")
    remote = f"{remote_dir}/{remote_name}"
    phone.push(local, remote)
    _record_staged(user_id, remote_name)
    # `adb push` keeps the laptop file's date; the gallery sorts by date, so make it "just now".
    try:
        phone.shell(f"touch {remote}", timeout=15)
    except Exception:  # noqa: BLE001 - the name already carries today's time
        pass
    try:
        phone.scan_media(remote)
    except Exception:  # noqa: BLE001 - the push already indexes it on this phone; the broadcast can hang
        pass
    return remote


def _push_via_mediastore(phone: Phone, local: Path, user_id: int, remote_name: str) -> str | None:
    """Stage a clip into a secondary space via `/data/local/tmp` + `content write`, avoiding Chrome."""
    return _stage_via_mediastore(
        phone,
        local,
        user_id,
        remote_name,
        collection="video",
        mime="video/mp4",
        rel_dir="Download",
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
        phone.shell(
            f"content insert --user {user_id} --uri {media_uri} "
            f"--bind _display_name:s:{remote_name} "
            f"--bind mime_type:s:{mime} "
            f"--bind relative_path:s:{rel_dir}/",
            timeout=20,
        )
        out = phone.shell(
            f"content query --user {user_id} --uri {media_uri} "
            f"--projection _id --where \"_display_name='{remote_name}'\"",
            timeout=15,
        )
    except Exception:  # noqa: BLE001 - fall back to browser download if MediaStore insert/query fails
        return None
    ids = re.findall(r"\b_id=(\d+)\b", out)
    if not ids:
        return None
    uri = f"{media_uri}/{ids[-1]}"

    tmp_remote = f"/data/local/tmp/{remote_name}"
    ok = False
    proj = "_id:_size:duration" if check_duration else "_id:_size"
    try:
        phone.push(local, tmp_remote)
        phone.shell(f"content write --user {user_id} --uri {uri} < {tmp_remote}", timeout=180)
        now_s = int(time.time())
        try:
            phone.shell(
                f"content update --user {user_id} --uri {uri} --bind date_modified:i:{now_s}",
                timeout=15,
            )
        except Exception:  # noqa: BLE001 - write already refreshed the entry on most builds
            pass
        try:
            phone.shell(
                f"am broadcast --user {user_id} -a android.intent.action.MEDIA_SCANNER_SCAN_FILE "
                f"-d file://{dest}",
                timeout=15,
            )
        except Exception:  # noqa: BLE001 - the scan is a nudge, not a requirement
            pass
        expected_size = local.stat().st_size
        deadline = time.monotonic() + 15.0
        for _ in range(15):
            meta = phone.shell(
                f"content query --user {user_id} --uri {uri} --projection {proj}",
                timeout=15,
            )
            size_m = re.search(r"\b_size=(\d+)\b", meta)
            dur_ok = True
            if check_duration:
                dur_m = re.search(r"\bduration=(\d+)\b", meta)
                dur_ok = bool(dur_m and int(dur_m.group(1)) > 0)
            if size_m and int(size_m.group(1)) == expected_size and dur_ok:
                ok = True
                return dest
            if time.monotonic() >= deadline:
                break
            time.sleep(1.0)
    except Exception:  # noqa: BLE001 - clean up partial MediaStore row and fall back if applicable
        pass
    finally:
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
        phone.scan_media(remote)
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
                phone.shell(
                    f"am broadcast --user {user_id} -a android.intent.action.MEDIA_SCANNER_SCAN_FILE "
                    f"-d file://{download}",
                    timeout=15,
                )
            except Exception:  # noqa: BLE001 - the scan is a nudge, not a requirement
                pass
    raise FileNotFoundError(f"the clip never reached the space's Downloads: {download}")


def find_media_uri(phone: Phone, user_id: int, remote: str) -> str | None:
    """The MediaStore URI of a pushed clip, for a share intent.

    A `file://` URI is refused by apps targeting Android N+, so the robot hands TikTok a `content://` one.
    Chrome adds ` (1)` when reusing a filename in Downloads, so match both exact and numbered copies.
    """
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
    tracked = _clear_staged(user_id)
    if user_id == 0:
        try:
            phone.shell(f"rm -f {media_store(0)}/{LEGACY_ROBOT_FOLDER}/robot-*.mp4", timeout=15)
        except Exception:  # noqa: BLE001 - best effort; MediaStore delete follows
            pass
        for fname in tracked:
            if re.fullmatch(r"[A-Za-z0-9._-]+", fname):
                try:
                    phone.shell(f"rm -f {media_store(0)}/{ROBOT_FOLDER}/{fname}", timeout=15)
                except Exception:  # noqa: BLE001
                    pass
    clauses = ["_display_name LIKE 'robot-%.mp4'"]
    for fname in tracked:
        if re.fullmatch(r"[A-Za-z0-9._-]+", fname):
            clauses.append(f"_display_name='{fname}'")
    where = " OR ".join(clauses)
    try:
        phone.shell(
            f"content delete --user {user_id} --uri content://media/external/video/media "
            f"--where \"{where}\"",
            timeout=20,
        )
    except Exception:  # noqa: BLE001 - gallery duration matching also guards against older clips
        pass

"""[NFP] The second path for a post's link: read it from the public profile on the laptop (no phone, no menus).

TikTok: `yt-dlp --flat-playlist` on `https://www.tiktok.com/@handle` lists the newest videos with id and upload time.
The post's own video is the newest one whose upload time is after the press (never an older one, never another
account's). Nothing here touches the phone, a login or a secret: it reads public pages only.
"""

from __future__ import annotations

import json
import logging
import shutil
import subprocess
import time

log = logging.getLogger("robotapp")


def _env() -> dict:
    """The process environment, with TMP/TEMP moved into data/ when the default temp folder cannot be written.

    A Low-integrity process (the Codex sandbox label on the venv python) cannot write %TEMP%, and a PyInstaller
    exe such as yt-dlp then stops with "Could not create temporary directory".
    """
    import os
    import tempfile
    from pathlib import Path

    env = dict(os.environ)
    try:
        with tempfile.TemporaryFile():
            return env
    except OSError:
        pass
    alt = Path(__file__).resolve().parent.parent / "data" / "tmp"
    try:
        alt.mkdir(parents=True, exist_ok=True)
        env["TMP"] = env["TEMP"] = str(alt)
    except OSError:
        pass
    return env


def _ytdlp() -> list[str] | None:
    exe = shutil.which("yt-dlp") or shutil.which("yt-dlp.exe")
    return [exe] if exe else None


def tiktok_newest(handle: str, count: int = 5, timeout_s: float = 60.0) -> list[dict]:
    """The newest public videos of a TikTok account, newest first: `{id, url, ts, title}`. [] when unreadable."""
    h = (handle or "").strip().lstrip("@")
    cmd = _ytdlp()
    if not h or not cmd:
        return []
    try:
        out = subprocess.run(
            [*cmd, "--flat-playlist", "--playlist-end", str(count), "-J", f"https://www.tiktok.com/@{h}"],
            capture_output=True, text=True, timeout=timeout_s, encoding="utf-8", errors="replace", env=_env(),
        )
        body = json.loads(out.stdout or "{}")
    except (subprocess.TimeoutExpired, ValueError, OSError) as exc:
        log.warning("weblink: could not list @%s on TikTok: %s", h, exc)
        return []
    rows = []
    for e in body.get("entries") or []:
        vid = str(e.get("id") or "")
        if vid.isdigit():
            rows.append({"id": vid, "url": f"https://www.tiktok.com/@{h}/video/{vid}", "ts": e.get("timestamp"),
                         "title": e.get("title") or ""})
    rows.sort(key=lambda r: r["ts"] or 0, reverse=True)
    return rows


def tiktok_post_link(handle: str, pressed_epoch: float | None, wait_s: float = 90.0, interval_s: float = 12.0,
                     slack_s: float = 180.0, sleep=time.sleep, clock=time.time) -> str | None:
    """The link of the video the press published: the newest public one uploaded after `pressed_epoch` (minus slack).

    Polls up to `wait_s` for the video to appear. With no `pressed_epoch` (a probe) it returns the newest one.
    """
    deadline = clock() + wait_s
    while True:
        rows = tiktok_newest(handle)
        for row in rows:
            if pressed_epoch is None or (row["ts"] and row["ts"] >= pressed_epoch - slack_s):
                return row["url"]
        if clock() >= deadline:
            return None
        sleep(interval_s)

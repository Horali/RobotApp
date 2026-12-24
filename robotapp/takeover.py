"""Finish a stuck sign-up in place instead of closing the app and starting again (owner, 2026-12-24).

When a flow stops on a screen that it does not know, the job keeps the app open and does single commands from
``data/takeover/cmd.json`` until ``done`` or ``abort``. The supervisor (an agent or the owner) sees each result in
``data/takeover/state.json`` and ``shot.png``. Off unless ``data/takeover/on.json`` holds ``{"wait_s": 900}``.

Each command needs a higher ``id`` than the last: ``{"id": 3, "do": "tap", "text": "Next"}``. ``do`` is one of: look, tap (text), tap_xy (x, y),
type (text), secret (types the saved password, never shown), drag (x1, y1, x2, y2), swipe_up, hide_keyboard, back,
open (package), done, abort. A CAPTCHA is never handled here: those stops end the job as before.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, Callable

from .log import Secret
from .ui import find_exact

NEVER = ("download from play", "i don't have my phone", "resend it")


def wait_seconds(data_dir: Path) -> float:
    try:
        return float(json.loads((data_dir / "takeover" / "on.json").read_text(encoding="utf-8")).get("wait_s") or 0)
    except (OSError, ValueError, AttributeError):
        return 0.0


def _low(text: str) -> str:
    return text.replace("’", "'").strip().lower()


def _do(cmd: dict[str, Any], phone: Any, screen: Any, user: int, secret: Secret | None) -> str:
    do = str(cmd.get("do") or "look")
    if do == "tap":
        text = str(cmd.get("text") or "")
        if _low(text) in NEVER:
            return f"refused: {text!r} is never tapped"
        button = find_exact(screen.elements(), text)
        if button is None:
            return f"not on screen: {text!r}"
        screen.tap(button)
    elif do == "tap_xy":
        screen.tap_xy(int(cmd["x"]), int(cmd["y"]))
    elif do == "type":
        screen.type_text(str(cmd["text"]), min_ms=80, max_ms=200)
    elif do == "secret":
        if secret is None:
            return "no saved password for this step"
        screen.type_secret(secret, index=0)
    elif do == "drag":
        screen.drag(int(cmd["x1"]), int(cmd["y1"]), int(cmd["x2"]), int(cmd["y2"]), steps=int(cmd.get("steps") or 20))
    elif do == "swipe_up":
        screen.swipe_up()
    elif do == "hide_keyboard":
        screen.hide_keyboard()
    elif do == "back":
        screen.press_back()
    elif do == "open":
        phone.start_app(str(cmd["package"]), user)
    elif do != "look":
        return f"unknown command {do!r}"
    return "ok"


def hold(
    phone: Any,
    screen: Any,
    *,
    data_dir: Path,
    app: str,
    user: int,
    why: str,
    secret: Secret | None = None,
    may_run: Callable[[], bool] = lambda: True,
    emit: Callable[[dict[str, Any]], None] = lambda _e: None,
    sleep: Callable[[float], None] = time.sleep,
) -> bool:
    """Keep the stuck app open and follow commands. True when the supervisor says ``done``."""
    wait_s = wait_seconds(data_dir)
    if wait_s <= 0:
        return False
    folder = data_dir / "takeover"
    hidden = secret.reveal() if secret is not None else ""

    def show(last_id: int, result: str) -> None:
        rows = []
        try:
            for e in screen.elements():
                text = e.text or e.desc or ""
                if (text or e.clickable) and "systemui" not in (e.resource_id or ""):
                    rows.append([text.replace(hidden, "***") if hidden else text, list(e.bounds), bool(e.clickable), bool(e.enabled)])
            screen.screenshot(folder / "shot.png")
        except Exception as exc:  # noqa: BLE001 - a bad read must not end the hold
            result += f"; read failed: {type(exc).__name__}: {str(exc)[:120]}"
        state = {"id": last_id, "app": app, "user": user, "why": why, "result": result, "screen": rows, "at": time.time()}
        (folder / "state.json").write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")

    cmd_file = folder / "cmd.json"

    def read_cmd() -> tuple[int, dict[str, Any]]:
        try:
            cmd = json.loads(cmd_file.read_text(encoding="utf-8"))
            return int(cmd["id"]), cmd
        except (OSError, ValueError, KeyError, TypeError):
            return 0, {}

    last_id = read_cmd()[0]      # an old command must never run on a new screen: ids only go up
    show(last_id, "holding")
    emit({"t": "ask", "name": "takeover", "app": app, "user": user, "why": why[:300], "wait_s": wait_s})
    deadline = time.monotonic() + wait_s
    while time.monotonic() < deadline and may_run():
        cmd_id, cmd = read_cmd()
        if cmd_id <= last_id:
            sleep(0.7)
            continue
        last_id, deadline = cmd_id, time.monotonic() + wait_s      # the wait starts again after each command
        if cmd.get("do") in ("done", "abort"):
            emit({"t": "info", "name": "takeover_end", "app": app, "how": cmd["do"]})
            return cmd["do"] == "done"
        try:
            result = _do(cmd, phone, screen, user, secret)
        except (KeyError, ValueError, TypeError) as exc:
            result = f"bad command: {type(exc).__name__}: {exc}"
        sleep(float(cmd.get("wait") or 2.5))
        show(last_id, result)
    emit({"t": "info", "name": "takeover_end", "app": app, "how": "timeout or too hot"})
    return False

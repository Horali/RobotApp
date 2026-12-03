"""2026-12-03: a closed or non-UTF-8 stdout must never crash a sitting mid-hold.

At 06:18 WIB on 2026-12-03 `print(..., flush=True)` raised `OSError: [Errno 22] Invalid argument` inside
`hold()`, the sitting died, and the space was dropped back to user 0 while an Instagram Reel uploaded.
"""

import builtins
import json

from robotapp import cli


def test_emit_survives_a_closed_stdout(monkeypatch, caplog) -> None:
    def broken(*args, **kwargs):
        raise OSError(22, "Invalid argument")

    monkeypatch.setattr(builtins, "print", broken)
    cli.emit({"t": "step", "name": "holding", "waited_s": 30})   # must not raise


def test_emit_falls_back_to_ascii_when_the_console_cannot_encode(monkeypatch) -> None:
    printed: list[str] = []
    calls = {"n": 0}

    def print_once_bad(*args, **kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            raise UnicodeEncodeError("charmap", "\U0001f62d", 0, 1, "character maps to <undefined>")
        printed.append(args[0])

    monkeypatch.setattr(builtins, "print", print_once_bad)
    cli.emit({"t": "done", "platform": "tiktok", "reason": "kicked 130 members \U0001f62d"})
    assert printed and "\\ud83d\\ude2d" in printed[0].lower()
    assert json.loads(printed[0])["platform"] == "tiktok"

"""Finishing a stuck sign-up in place (robotapp/takeover.py)."""

import json

from robotapp import takeover
from robotapp.log import Secret
from robotapp.ui import Element


def el(text="", desc="") -> Element:
    return Element(text=text, desc=desc, resource_id="", bounds=(0, 0, 100, 100), clickable=True)


class Screen:
    def __init__(self) -> None:
        self.taps, self.rows = [], [el("Next"), el("hunter2 is shown"), el("I don’t have my phone")]

    def elements(self):
        return self.rows

    def tap(self, e) -> None:
        self.taps.append(e.text)

    def screenshot(self, path) -> None:
        path.write_bytes(b"png")


def run(tmp_path, commands, **kw):
    folder = tmp_path / "takeover"
    folder.mkdir()
    (folder / "on.json").write_text('{"wait_s": 5}')
    (folder / "cmd.json").write_text('{"id": 99, "do": "done"}')      # left from an old run: must not count
    todo, screen, results = list(commands), Screen(), []

    def sleep(_s) -> None:
        results.append(json.loads((folder / "state.json").read_text(encoding="utf-8")))
        if todo:
            (folder / "cmd.json").write_text(json.dumps(todo.pop(0)))

    done = takeover.hold(None, screen, data_dir=tmp_path, app="tiktok", user=11, why="stuck", secret=Secret("hunter2"), sleep=sleep, **kw)
    return done, screen, results


def test_commands_run_once_and_done_ends_the_hold(tmp_path) -> None:
    done, screen, results = run(tmp_path, [{"id": 101, "do": "tap", "text": "Next"}, {"id": 102, "do": "done"}])
    assert done is True and screen.taps == ["Next"]
    assert "hunter2" not in json.dumps(results)


def test_owner_only_buttons_are_refused(tmp_path) -> None:
    done, screen, _ = run(tmp_path, [{"id": 101, "do": "tap", "text": "I don't have my phone"}, {"id": 102, "do": "abort"}])
    assert done is False and screen.taps == []


def test_off_by_default_and_stops_when_too_hot(tmp_path) -> None:
    assert takeover.hold(None, Screen(), data_dir=tmp_path, app="tiktok", user=11, why="x") is False
    assert run(tmp_path, [{"id": 101, "do": "done"}], may_run=lambda: False)[0] is False


def test_owner_extra_try_is_for_one_space_and_one_day(tmp_path):
    import json
    from datetime import date

    from robotapp.slot_swap import _owner_extra_tries

    day = date(2026, 12, 24)
    assert _owner_extra_tries(tmp_path, 12, day) == 0
    (tmp_path / "extra_tries.json").write_text(json.dumps({"date": "2026-12-24", "user": 12, "extra": 9}), encoding="utf-8")
    assert _owner_extra_tries(tmp_path, 12, day) == 2
    assert _owner_extra_tries(tmp_path, 11, day) == 0
    assert _owner_extra_tries(tmp_path, 12, date(2026, 12, 25)) == 0


def test_waits_until_android_lists_the_accounts(monkeypatch):
    from robotapp import slot_swap

    answers = iter([False, False, True])
    monkeypatch.setattr(slot_swap, "account_in_space", lambda *_a: next(answers))
    waits = []
    assert slot_swap._account_shows_up(None, 12, "a@gmail.com", sleep=waits.append)
    assert waits == [5.0, 5.0]

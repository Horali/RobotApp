"""The shared phone lock (PLAN §9): one holder at a time, stale locks are taken over, only the holder releases."""

import json
import os
from datetime import datetime, timedelta

import pytest

from robotapp.window import WIB, LockHeld, PhoneLock


def lock_at(tmp_path, holder: str = "robotapp") -> PhoneLock:
    return PhoneLock(holder=holder, path=tmp_path / "phone.lock")


def test_take_and_release(tmp_path) -> None:
    lock = lock_at(tmp_path)
    assert lock.read() is None
    info = lock.acquire()
    assert info.holder == "robotapp"
    assert lock.held_by_me()
    assert lock.release() is True
    assert lock.read() is None


def test_a_second_holder_is_refused(tmp_path) -> None:
    first = lock_at(tmp_path, "robotapp")
    first.acquire()
    second = lock_at(tmp_path, "other-script")
    with pytest.raises(LockHeld) as caught:
        second.acquire(wait_s=0.1)
    assert "robotapp" in str(caught.value)


def test_only_the_holder_releases(tmp_path) -> None:
    holder = lock_at(tmp_path, "robotapp")
    holder.acquire()
    stranger = lock_at(tmp_path, "other-script")
    assert stranger.release() is False
    assert holder.read() is not None


def test_a_stale_lock_is_taken_over(tmp_path) -> None:
    path = tmp_path / "phone.lock"
    past = (datetime.now(WIB) - timedelta(minutes=5)).isoformat(timespec="seconds")
    path.write_text(
        json.dumps({"holder": "gone", "pid": os.getpid() + 999999, "since": past, "until": past}),
        encoding="utf-8",
    )
    info = lock_at(tmp_path).acquire()
    assert info.holder == "robotapp"


def test_a_lock_taken_after_the_window_is_not_stale_at_once(tmp_path, monkeypatch) -> None:
    """Regression: the lock's `until` used to be today's 10:00, so a lock taken in the evening was born stale."""
    from datetime import datetime as real_datetime

    from robotapp import window as window_module

    evening = real_datetime(2026, 11, 18, 20, 36, tzinfo=WIB)
    monkeypatch.setattr(window_module, "now_wib", lambda: evening)
    path = tmp_path / "phone.lock"
    info = PhoneLock(path=path).acquire()
    until = datetime.fromisoformat(info.until)
    assert until > evening
    with pytest.raises(LockHeld):
        PhoneLock(holder="other-script", path=path).acquire(wait_s=0.1)


def test_a_live_holder_is_not_taken_over(tmp_path) -> None:
    path = tmp_path / "phone.lock"
    future = (datetime.now(WIB) + timedelta(hours=1)).isoformat(timespec="seconds")
    path.write_text(
        json.dumps({"holder": "busy", "pid": os.getpid(), "since": "2026-11-18T06:00:00", "until": future}),
        encoding="utf-8",
    )
    with pytest.raises(LockHeld):
        lock_at(tmp_path).acquire(wait_s=0.1)


def test_fallback_lock_shared_across_cli_take_status_acquire_and_release(tmp_path, monkeypatch, capsys) -> None:
    from robotapp import cli

    local_dir = tmp_path / "local"
    data_dir = tmp_path / "data"
    primary = local_dir / "PhoneLock" / "phone.lock"
    fallback = data_dir / "phone.lock"
    monkeypatch.setenv("LOCALAPPDATA", str(local_dir))
    monkeypatch.setenv("ROBOTAPP_DATA", str(data_dir))

    real_open = os.open

    low = tmp_path / "LocalLow" / "PhoneLock" / "phone.lock"

    def _deny_primary(path, flags, mode=0o777):
        if os.fspath(path) in (str(primary), str(low)):
            raise PermissionError("sandboxed AppData")
        return real_open(path, flags, mode)

    monkeypatch.setattr(os, "open", _deny_primary)
    assert cli.main(["lock", "take"]) == cli.EXIT_OK
    assert "taken until" in capsys.readouterr().out
    assert fallback.exists()
    assert not primary.exists()
    assert json.loads(fallback.read_text(encoding="utf-8"))["pid"] == 0

    # Simulate an unsandboxed caller where AppData is writable: it must still see the fallback lock.
    monkeypatch.setattr(os, "open", real_open)
    assert cli.main(["lock", "status"]) == cli.EXIT_OK
    assert capsys.readouterr().out.strip().startswith("held by robotapp (pid 0)")

    with pytest.raises(LockHeld):
        PhoneLock(holder="other", fallback=fallback).acquire(wait_s=0.05)

    assert cli.main(["lock", "take", "--holder", "other"]) == cli.EXIT_LOCKED
    capsys.readouterr()

    assert cli.main(["lock", "release", "--holder", "other"]) == cli.EXIT_OK
    assert capsys.readouterr().out.strip() == "not ours to release"
    assert fallback.exists()

    assert cli.main(["lock", "release"]) == cli.EXIT_OK
    assert capsys.readouterr().out.strip() == "released"
    assert not fallback.exists()

    assert cli.main(["lock", "status"]) == cli.EXIT_OK
    assert capsys.readouterr().out.strip() == "free"


def test_lock_status_reports_free_for_stale_fallback_lock(tmp_path, monkeypatch, capsys) -> None:
    from robotapp import cli

    local_dir = tmp_path / "local"
    data_dir = tmp_path / "data"
    fallback = data_dir / "phone.lock"
    monkeypatch.setenv("LOCALAPPDATA", str(local_dir))
    monkeypatch.setenv("ROBOTAPP_DATA", str(data_dir))

    data_dir.mkdir(parents=True, exist_ok=True)
    past = (datetime.now(WIB) - timedelta(minutes=5)).isoformat(timespec="seconds")
    fallback.write_text(
        json.dumps({"holder": "robotapp", "pid": 0, "since": past, "until": past}),
        encoding="utf-8",
    )
    assert cli.main(["lock", "status"]) == cli.EXIT_OK
    assert capsys.readouterr().out.strip() == "free"

    future = (datetime.now(WIB) + timedelta(minutes=10)).isoformat(timespec="seconds")
    fallback.write_text(
        json.dumps({"holder": "dead-job", "pid": os.getpid() + 999999, "since": past, "until": future}),
        encoding="utf-8",
    )
    assert cli.main(["lock", "status"]) == cli.EXIT_OK
    assert capsys.readouterr().out.strip() == "free"


def test_low_integrity_python_takes_the_locallow_lock(tmp_path, monkeypatch) -> None:
    """2026-12-11: a Low-integrity venv python cannot write %LOCALAPPDATA%; it uses AppData\\LocalLow."""
    local_dir = tmp_path / "Local"
    monkeypatch.setenv("LOCALAPPDATA", str(local_dir))
    monkeypatch.setenv("ROBOTAPP_DATA", str(tmp_path / "data"))
    primary = local_dir / "PhoneLock" / "phone.lock"
    real_open = os.open

    def _deny_primary(path, flags, mode=0o777):
        if os.fspath(path) == str(primary):
            raise PermissionError("low integrity")
        return real_open(path, flags, mode)

    monkeypatch.setattr(os, "open", _deny_primary)
    lock = PhoneLock(holder="robotapp")
    lock.acquire()
    assert lock.path == tmp_path / "LocalLow" / "PhoneLock" / "phone.lock"
    monkeypatch.setattr(os, "open", real_open)
    with pytest.raises(LockHeld):
        PhoneLock(holder="other").acquire(wait_s=0.05)
    assert lock.release()

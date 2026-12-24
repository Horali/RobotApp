"""The 06:00-10:00 rule (PLAN §7.2, §9). The clock is injected, so these tests never depend on the real time."""

from datetime import datetime

import pytest

from robotapp.window import (
    WIB,
    OutsideWindow,
    WindowGuard,
    describe,
    describe_account,
    describe_warmup,
    in_account_window,
    in_warmup_window,
    in_window,
    next_window_start,
    post_allowed,
    seconds_left,
    warmup_active_allowed,
    warmup_seconds_left,
    warmup_start_allowed,
)


def at(hour: int, minute: int = 0) -> datetime:
    return datetime(2026, 11, 18, hour, minute, tzinfo=WIB)


@pytest.mark.parametrize(
    "moment, inside",
    [
        (at(5, 59), False),
        (at(6, 0), True),
        (at(9, 59), True),
        (at(10, 0), False),
        (at(23, 30), False),
    ],
)
def test_in_window(moment: datetime, inside: bool) -> None:
    assert in_window(moment) is inside


def test_no_post_after_0955() -> None:
    assert post_allowed(at(9, 54)) is True
    assert post_allowed(at(9, 55)) is False
    assert post_allowed(at(6, 0)) is True
    assert post_allowed(at(5, 59)) is False


def test_guard_refuses_outside_and_names_the_reason(monkeypatch) -> None:
    monkeypatch.delenv("ROBOTAPP_BUILD_MODE", raising=False)  # a test never inherits the shell
    guard = WindowGuard(clock=lambda: at(3, 0))
    with pytest.raises(OutsideWindow) as caught:
        guard.check("read the screen")
    assert "06:00-10:00" in str(caught.value)
    assert "06:00" in describe(at(3, 0))


def test_guard_allows_inside_and_post_cutoff(monkeypatch) -> None:
    monkeypatch.delenv("ROBOTAPP_BUILD_MODE", raising=False)
    WindowGuard(clock=lambda: at(7, 0)).check("read the screen")
    WindowGuard(clock=lambda: at(7, 0)).check_post("press Post")
    with pytest.raises(OutsideWindow):
        WindowGuard(clock=lambda: at(9, 56)).check_post("press Post")


def test_build_mode_lets_the_guard_pass_outside(monkeypatch) -> None:
    """ROBOTAPP_BUILD_MODE=1 is the user's build-time allowance: the phone may be used at 3 AM."""
    monkeypatch.setenv("ROBOTAPP_BUILD_MODE", "1")
    WindowGuard(clock=lambda: at(3, 0)).check("read the screen")
    WindowGuard(clock=lambda: at(3, 0)).check_post("press Post")
    monkeypatch.setenv("ROBOTAPP_BUILD_MODE", "0")
    with pytest.raises(OutsideWindow):
        WindowGuard(clock=lambda: at(3, 0)).check("read the screen")


def test_seconds_left_and_next_start() -> None:
    assert seconds_left(at(9, 0)) == 3600
    assert seconds_left(at(11, 0)) == 0
    assert next_window_start(at(3, 0)) == at(6, 0)
    assert next_window_start(at(11, 0)) == datetime(2026, 11, 19, 6, 0, tzinfo=WIB)


@pytest.mark.parametrize(
    "moment, inside",
    [
        (at(0, 0), True),
        (at(4, 59), True),
        (at(5, 0), False),
        (at(6, 30), False),
        (at(23, 59), False),
    ],
)
def test_in_warmup_window(moment: datetime, inside: bool) -> None:
    assert in_warmup_window(moment) is inside
    assert in_window(at(2, 0)) is False


def test_warmup_cutoffs_and_hard_post_block(monkeypatch) -> None:
    assert warmup_start_allowed(at(0, 0)) is True
    assert warmup_start_allowed(at(4, 44)) is True
    assert warmup_start_allowed(at(4, 45)) is False
    assert warmup_active_allowed(at(4, 54)) is True
    assert warmup_active_allowed(at(4, 55)) is False
    assert warmup_seconds_left(at(4, 50)) == 300
    assert warmup_seconds_left(at(5, 0)) == 0

    monkeypatch.delenv("ROBOTAPP_BUILD_MODE", raising=False)
    w_guard = WindowGuard(clock=lambda: at(2, 0), mode="warmup")
    w_guard.check("read the screen")
    with pytest.raises(OutsideWindow):
        w_guard.check_post("press Post")

    # Even with build mode or allow_outside, warmup guard NEVER allows check_post
    monkeypatch.setenv("ROBOTAPP_BUILD_MODE", "1")
    with pytest.raises(OutsideWindow):
        WindowGuard(clock=lambda: at(2, 0), allow_outside=True, mode="warmup").check_post("press Share")

    monkeypatch.delenv("ROBOTAPP_BUILD_MODE", raising=False)
    for bad_hour in (at(5, 5), at(7, 0)):
        with pytest.raises(OutsideWindow) as caught:
            WindowGuard(clock=lambda: bad_hour, mode="warmup").check("touch the phone")
        assert "00:00-05:00" in str(caught.value)
    assert "warmup window" in describe_warmup(at(2, 0))


@pytest.mark.parametrize(
    "moment, inside",
    [
        (at(9, 59), False),
        (at(10, 0), True),
        (at(16, 45), True),
        (at(23, 29), True),
        (at(23, 30), False),
        (at(2, 0), False),
    ],
)
def test_in_account_window(moment: datetime, inside: bool) -> None:
    assert in_account_window(moment) is inside


def test_account_guard_allows_window_and_blocks_post(monkeypatch) -> None:
    monkeypatch.delenv("ROBOTAPP_BUILD_MODE", raising=False)
    a_guard = WindowGuard(clock=lambda: at(14, 0), mode="account")
    a_guard.check("read the screen")
    with pytest.raises(OutsideWindow):
        a_guard.check_post("press Post")

    monkeypatch.setenv("ROBOTAPP_BUILD_MODE", "1")
    with pytest.raises(OutsideWindow):
        WindowGuard(clock=lambda: at(14, 0), allow_outside=True, mode="account").check_post("press Share")

    monkeypatch.delenv("ROBOTAPP_BUILD_MODE", raising=False)
    for bad_hour in (at(8, 30), at(23, 35)):
        with pytest.raises(OutsideWindow) as caught:
            WindowGuard(clock=lambda: bad_hour, mode="account").check("touch the phone")
        assert "10:00-23:30" in str(caught.value)
    assert "inside the account window" in describe_account(at(14, 0))
    assert "outside the 10:00-23:30 account window" in describe_account(at(9, 0))


def test_cleanup_allows_teardown_outside_window_but_still_blocks_post(monkeypatch) -> None:
    monkeypatch.delenv("ROBOTAPP_BUILD_MODE", raising=False)
    for mode, moment in (("post", at(10, 5)), ("warmup", at(5, 5)), ("account", at(9, 0))):
        guard = WindowGuard(clock=lambda m=moment: m, allow_outside=False, mode=mode)
        with pytest.raises(OutsideWindow):
            guard.check("switch user")
        with guard.cleanup():
            guard.check("switch user 0")
            with guard.cleanup():
                guard.check("stop secondary user")
            guard.check("restore timezone")
            with pytest.raises(OutsideWindow):
                guard.check_post("press Post")
        with pytest.raises(OutsideWindow):
            guard.check("after cleanup")



def test_prep_mode_allows_checks_before_the_window_but_never_a_post(monkeypatch) -> None:
    """2026-12-11: robot_watch's pre-flight uses prep mode, not BUILD MODE: checks 05:30-10:05, never a Post."""
    monkeypatch.delenv("ROBOTAPP_BUILD_MODE", raising=False)
    monkeypatch.setenv("ROBOTAPP_PREP_MODE", "1")
    WindowGuard(clock=lambda: at(5, 35)).check("sync phone Wi-Fi with laptop")
    WindowGuard(clock=lambda: at(10, 3)).check("check the VPN")
    with pytest.raises(OutsideWindow):
        WindowGuard(clock=lambda: at(5, 35)).check_post("press Post")
    with pytest.raises(OutsideWindow):
        WindowGuard(clock=lambda: at(5, 0)).check("read the screen")
    with pytest.raises(OutsideWindow):
        WindowGuard(clock=lambda: at(10, 10)).check("read the screen")


def test_window_override_file_moves_one_day_only(monkeypatch, tmp_path) -> None:
    """2026-12-11: a dated window_override.json moves the post window for that date only."""
    import json

    from robotapp import window as w

    monkeypatch.delenv("ROBOTAPP_BUILD_MODE", raising=False)
    monkeypatch.setattr(w, "window_override_path", lambda: tmp_path / "window_override.json")
    (tmp_path / "window_override.json").write_text(
        json.dumps({"date": "2026-11-18", "start": "11:00", "end": "14:00"}), encoding="utf-8")
    assert in_window(at(12, 0)) and not in_window(at(7, 0))
    assert post_allowed(at(13, 54)) and not post_allowed(at(13, 56))
    nxt = datetime(2026, 11, 19, 7, 0, tzinfo=WIB)
    assert in_window(nxt)


def test_all_day_mode_opens_everything_except_posting() -> None:
    from robotapp import window as w

    for hour in (5, 7, 12, 20):
        assert not w.warmup_start_allowed(at(hour, 30))
    path = w.all_day_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('{"on": true}', encoding="utf-8")
    for hour in (0, 5, 7, 12, 23):
        moment = at(hour, 30)
        assert w.warmup_start_allowed(moment) and w.in_account_window(moment) and w.swap_window_allowed(moment)
        for mode in ("warmup", "account", "swap"):
            guard = WindowGuard(clock=lambda m=moment: m, mode=mode)
            guard.check("touch the phone")
            with pytest.raises(OutsideWindow):
                guard.check_post("press Share")
    assert not w.warmup_start_allowed(at(23, 50))
    assert not w.warmup_active_allowed(at(23, 56))
    assert not w.post_allowed(at(12, 30))
    with pytest.raises(OutsideWindow):
        WindowGuard(clock=lambda: at(12, 30)).check_post("press Share")
    path.write_text("broken", encoding="utf-8")
    assert not w.all_day()

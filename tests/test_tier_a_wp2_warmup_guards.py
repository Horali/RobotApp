"""Focused Tier A WP2 regression tests: warmup guards, focus/lockscreen recovery, & writes."""

from __future__ import annotations

import random
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from robotapp.adb import AdbLinkLostError, AdbPhone
from robotapp.errors import NeedsHuman, NonRecoverableStop
from robotapp.fake import FakePhone, FakeScreen, fake_warmup_guard
from robotapp.human import Humanizer
from robotapp.journal import POSTED, UNSURE, Journal
from robotapp.ui import Element
from robotapp.upload_watch import parse_upload_notifications
from robotapp.warmup import feed_enrich
from robotapp.warmup import instagram as ig_mod
from robotapp.warmup import youtube as yt_mod
from robotapp.warmup.base import SessionCutoff, WarmupSessionDriver, WarmupSpec, filter_app_elements
from robotapp.warmup.first_post import refresh_feed_tab
from robotapp.warmup.instagram import InstagramWarmup
from robotapp.warmup.niche_writes import (
    _read_live_write_elements,
    maybe_follow_inline_niche_creator,
    maybe_like_current_niche_item,
)
from robotapp.warmup.replay_screen import SimClock, build_vtubers_spec
from robotapp.warmup.tiktok import TikTokWarmup
from robotapp.warmup.youtube import YouTubeWarmup
from robotapp.warmup.youtube_route import GuardedRecoveryResult, recover_from_blank_shorts_grid
from robotapp.window import BUILD_MODE_ENV, LockHeld, OutsideWindow, WIB

_WALL_OK = datetime(2026, 12, 16, 2, 0, 0, tzinfo=WIB)


class _StubAdbPhone(AdbPhone):
    def __init__(
        self,
        *,
        focus: str = "",
        shell_map: dict[str, str] | None = None,
        fore: tuple[str, int] = ("com.google.android.youtube", 11),
    ) -> None:
        self.serial = "192.168.1.52:5555"
        self._link_lost_since = None
        self.link_dead_limit_s = 120.0
        self._focus = focus
        self._shell_map = dict(shell_map or {})
        self._fore = fore
        self.shell_cmds: list[str] = []
        self.stopped: list[tuple[str, int]] = []
        self.started: list[tuple[str, int]] = []
        self.focus_calls = 0

    def battery(self):
        return SimpleNamespace(temperature_c=38.0, level=85)

    def focused_window(self) -> str:
        self.focus_calls += 1
        return self._focus

    def fore_app(self) -> tuple[str, int]:
        return self._fore

    def start_app(self, package: str, user: int = 0) -> None:
        self.started.append((package, user))

    def force_stop(self, package: str, user: int = 0) -> str:
        self.stopped.append((package, user))
        return ""

    def shell(self, cmd: str, timeout: int | float = 60) -> str:
        self.shell_cmds.append(cmd)
        for key, val in self._shell_map.items():
            if key in cmd:
                return val
        return ""


def _make_driver(
    platform: str,
    *,
    phone: Any = None,
    screen: Any = None,
    clock: SimClock | None = None,
    wall: datetime = _WALL_OK,
    user: int = 11,
    brand_id: str = "other_brand",
    brand: str = "Other Brand",
    day_index: int = 1,
    watch_time_s: int = 300,
    test_mode: bool = False,
    account_handle: str = "",
    must_finish_by: datetime | None = None,
    events: list[dict[str, Any]] | None = None,
) -> WarmupSessionDriver:
    clk = clock or SimClock(start=100.0)
    ev_list = events if events is not None else []
    spec = WarmupSpec(
        job_id=f"wp2-{platform}",
        brand=brand,
        brand_id=brand_id,
        user=user,
        proxy_id="",
        profile_id=f"prof-{platform}",
        platform=platform,
        day_index=day_index,
        targets={"watch_time_s": watch_time_s, "likes": 5, "follows": 3, "subscribes": 3, "saves": 0, "comments": 0},
        account_handle=account_handle,
        own_handles={account_handle} if account_handle else set(),
        niche_keywords={"vtuber", "hololive"},
        test_mode=test_mode,
        must_finish_by=must_finish_by,
    )
    ph = phone if phone is not None else FakePhone(guard=fake_warmup_guard())
    sc = screen if screen is not None else FakeScreen()
    drv = WarmupSessionDriver(
        spec,
        ph,
        sc,
        ev_list.append,
        clock=clk.now,
        sleep=clk.sleep,
        wall_clock=lambda: wall + timedelta(seconds=clk.now() - 100.0),
        rng=random.Random(42),
    )
    drv.app_package = {
        "tiktok": "com.zhiliaoapp.musically",
        "instagram": "com.instagram.android",
        "youtube": "com.google.android.youtube",
    }[platform]
    return drv


# ---------------------------------------------------------------------------
# 1. C4: watch_slice_loop check_environment ordering & env stall exclusion
# ---------------------------------------------------------------------------


def test_c4_watch_slice_loop_checks_env_before_tracker_and_excludes_env_stall_time() -> None:
    clock = SimClock(start=100.0)
    phone = _StubAdbPhone()
    driver = _make_driver("tiktok", phone=phone, clock=clock)
    call_order: list[str] = []

    class _Tracker:
        def is_active(self) -> bool:
            return True

        def sample(self, elapsed_s: float, *, allow_screen_read: bool = True):
            call_order.append(f"sample:{elapsed_s:.1f}:{allow_screen_read}")
            clock.sleep(0.2)
            return None

        def planned_watch_s(self, real_len: float) -> float:
            return real_len

    env_calls = {"n": 0}

    def _slow_env(_els=None) -> None:
        env_calls["n"] += 1
        call_order.append(f"env:{env_calls['n']}")
        # Simulate a 20 s VPN rebuild on call 1 and a 12 s Play-sheet dismissal on call 2.
        clock.sleep(20.0 if env_calls["n"] == 1 else 12.0)

    driver.check_environment = _slow_env  # type: ignore[method-assign]
    driver._active_len_tracker = _Tracker()  # type: ignore[assignment]
    driver.begin_item("niche", est_len_s=20.0, len_src="typical")

    spent = driver.watch_slice_loop(6.0)

    # First check_environment MUST run before tracker.sample(0.0, allow_screen_read=False).
    assert call_order[0] == "env:1"
    assert call_order[1] == "sample:0.0:False"
    # The 32+ s spent inside check_environment must NOT be credited as watched video seconds.
    assert 5.8 <= spent <= 7.0
    assert abs(driver.watch_s - spent) < 1e-6
    assert driver.item is not None and abs(driver.item["watched_s"] - spent) < 1e-6
    assert clock.now() - 100.0 >= 38.0


# ---------------------------------------------------------------------------
# 2. H-C17-1: empty filtered elements fallback, u0 NotificationShade/Keyguard, tight GMS Help
# ---------------------------------------------------------------------------


def test_h_c17_1_empty_elements_runs_focused_window_fallback_and_detects_u0_lockscreen(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clock = SimClock(start=100.0)
    phone = _StubAdbPhone(
        focus="mCurrentFocus=Window{99a u0 NotificationShade}",
        shell_map={"dumpsys window policy": "isStatusBarKeyguard=true"},
    )
    driver = _make_driver("youtube", phone=phone, clock=clock, user=11)
    woke: list[int] = []
    monkeypatch.setattr("robotapp.spaces.wake_screen_stealth", lambda _p, user_id=0, **_kw: woke.append(user_id))
    monkeypatch.setattr("robotapp.spaces._keyguard_showing", lambda _p: False)
    monkeypatch.setattr(driver, "_resume_app_after_vpn", lambda _dl: True)

    # Caller passed filter_app_elements(lockscreen) -> [] (empty list, NOT None).
    assert driver._recover_focus_and_os_overlays([]) is True
    assert phone.focus_calls == 1
    assert woke == [11]

    # Keyguard / Bouncer with u0 and no '/activity' must also trigger fail-closed bouncer stop.
    phone_bouncer = _StubAdbPhone(focus="mFocusedWindow=Window{abc u0 KeyguardBouncer}")
    drv_bouncer = _make_driver("tiktok", phone=phone_bouncer, clock=SimClock(start=100.0), user=11)
    with pytest.raises(NonRecoverableStop) as exc_info:
        drv_bouncer._recover_focus_and_os_overlays([])
    assert exc_info.value.scope == "phone" and exc_info.value.kind == "needs_human"


def test_h_c17_1_gms_help_recovery_tightened_to_gh_prefix_ignores_gms_signin() -> None:
    backs: list[int] = []
    signin_els = [
        Element(resource_id="com.google.android.gms:id/signin_button", text="Sign in", bounds=(100, 500, 900, 620)),
    ]
    gh_els = [
        Element(resource_id="com.google.android.gms:id/gh_help_toolbar_text", desc="Help", bounds=(100, 120, 400, 200)),
    ]

    class _Scr:
        def size(self):
            return (1080, 2460)

        def elements(self):
            return list(signin_els)

        def press_back(self):
            backs.append(1)

    driver = _make_driver("youtube", screen=_Scr(), clock=SimClock(start=100.0))
    assert driver._recover_focus_and_os_overlays(gh_els) is True
    # Only the initial Back for gh_ overlay; must NOT press a second Back on gms:id/signin_button!
    assert len(backs) == 1


def test_h_c17_1_youtube_safe_filter_open_search_edit_and_route_pass_unfiltered_raw() -> None:
    lock_raw = [
        Element(resource_id="com.android.systemui:id/keyguard_pin_view", bounds=(0, 0, 1080, 2460)),
    ]
    seen_env: list[list[Element] | None] = []

    class _LockScreen:
        def size(self):
            return (1080, 2460)

        def elements(self, *, force_ocr: bool = False):
            return list(lock_raw)

        def press_back(self):
            pass

    driver = _make_driver("youtube", screen=_LockScreen(), clock=SimClock(start=100.0))
    orig_check = driver.check_environment

    def _spy_check(els=None):
        seen_env.append(els)
        return orig_check(els)

    driver.check_environment = _spy_check  # type: ignore[method-assign]
    yt = YouTubeWarmup(driver)

    # 1) _with_optional_ocr safe_filter must pass raw lockscreen (raises NonRecoverableStop on PIN).
    with pytest.raises(NonRecoverableStop):
        yt._with_optional_ocr(lambda els: next((e for e in els if e.says("Search")), None))
    assert seen_env and any(e.resource_id == "com.android.systemui:id/keyguard_pin_view" for e in (seen_env[-1] or []))

    # 2) _open_search_edit must pass raw lockscreen to check_environment.
    seen_env.clear()
    with pytest.raises(NonRecoverableStop):
        yt._open_search_edit()
    assert seen_env and any(e.resource_id == "com.android.systemui:id/keyguard_pin_view" for e in (seen_env[-1] or []))

    # 3) youtube_route.recover_from_blank_shorts_grid must pass raw lockscreen to check_environment.
    seen_env.clear()
    phone = FakePhone(guard=fake_warmup_guard())
    phone.fore_app = lambda: ("com.google.android.youtube", 11)  # type: ignore[method-assign]
    drv_r = _make_driver("youtube", phone=phone, screen=_LockScreen(), clock=SimClock(start=100.0))
    orig_r = drv_r.check_environment
    drv_r.check_environment = lambda els=None: (seen_env.append(els), orig_r(els))[1]  # type: ignore[method-assign]
    yt_r = YouTubeWarmup(drv_r)
    with pytest.raises(NonRecoverableStop):
        recover_from_blank_shorts_grid(yt_r, expected_query="hololive")
    assert seen_env and any(e.resource_id == "com.android.systemui:id/keyguard_pin_view" for e in (seen_env[-1] or []))

    # 4) TikTok and Instagram _read_checked_elements also pass unfiltered SystemUI elements before filtering.
    for plat, cls in (("tiktok", TikTokWarmup), ("instagram", InstagramWarmup)):
        seen_env.clear()
        drv_p = _make_driver(plat, screen=_LockScreen(), clock=SimClock(start=100.0))
        orig_p = drv_p.check_environment
        drv_p.check_environment = lambda els=None, _o=orig_p: (seen_env.append(els), _o(els))[1]  # type: ignore[method-assign]
        with pytest.raises(NonRecoverableStop):
            cls(drv_p)._read_checked_elements()
        assert seen_env and any(e.resource_id == "com.android.systemui:id/keyguard_pin_view" for e in (seen_env[-1] or []))


# ---------------------------------------------------------------------------
# 3. H-C17-2: PIN/bouncer fail-closed, User 0 fail-closed, unlocked shade collapse-only, window clamp
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "rid",
    [
        "com.android.systemui:id/keyguard_pin_view",
        "com.android.systemui:id/keyguard_password_view",
        "com.android.systemui:id/keyguard_pattern_view",
        "com.android.systemui:id/bouncer_container",
        "com.android.systemui:id/passwordEntry",
        "com.android.systemui:id/pinEntry",
    ],
)
def test_h_c17_2_secured_lockscreen_and_user0_fail_closed_never_swipe(
    rid: str, monkeypatch: pytest.MonkeyPatch,
) -> None:
    woke: list[Any] = []
    monkeypatch.setattr("robotapp.spaces.wake_screen_stealth", lambda *a, **k: woke.append(a))

    els = [Element(resource_id=rid, bounds=(0, 0, 1080, 2460))]
    assert WarmupSessionDriver._detect_focus_hijack("tiktok", els) == "screen_locked_secure"

    drv = _make_driver("tiktok", user=11)
    with pytest.raises(NonRecoverableStop) as exc_info:
        drv._recover_focus_and_os_overlays(els)
    assert exc_info.value.scope == "phone" and exc_info.value.kind == "needs_human"
    assert woke == []

    # User 0 even with non-PIN faceunlock lockscreen MUST fail closed without waking/swiping.
    u0_lock = [Element(resource_id="com.android.systemui:id/faceunlock_view", bounds=(400, 100, 680, 300))]
    drv_u0 = _make_driver("tiktok", user=0, brand_id="f3a1aa5a")
    with pytest.raises(NonRecoverableStop) as exc_u0:
        drv_u0._recover_focus_and_os_overlays(u0_lock)
    assert exc_u0.value.scope == "phone" and exc_u0.value.kind == "needs_human"
    assert woke == []


def test_h_c17_2_unlocked_notification_shade_collapses_statusbar_only_and_propagates_fatal(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    woke: list[Any] = []
    monkeypatch.setattr("robotapp.spaces.wake_screen_stealth", lambda *a, **k: woke.append(a))

    shade_els = [
        Element(resource_id="com.android.systemui:id/scrim_behind", bounds=(0, 0, 1080, 2460)),
        Element(resource_id="com.android.systemui:id/notification_panel", bounds=(0, 0, 1080, 2460)),
    ]
    assert WarmupSessionDriver._detect_focus_hijack("instagram", shade_els) == "notification_shade"

    phone = _StubAdbPhone(fore=("com.instagram.android", 11))
    drv = _make_driver("instagram", phone=phone, user=11)
    monkeypatch.setattr(drv, "_resume_app_after_vpn", lambda _dl: True)

    assert drv._recover_focus_and_os_overlays(shade_els) is True
    assert woke == []
    assert "cmd statusbar collapse" in phone.shell_cmds
    assert not any("swipe" in c for c in phone.shell_cmds)

    # Fatal stop from statusbar collapse must propagate.
    def _boom_shell(cmd: str, timeout: int | float = 60) -> str:
        raise OutsideWindow("blackout")

    phone.shell = _boom_shell  # type: ignore[method-assign]
    with pytest.raises(OutsideWindow):
        drv._recover_focus_and_os_overlays(shade_els)


def test_h_c17_2_secondary_screen_locked_clamps_window_verifies_keyguard_and_legacy_stub(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    lock_els = [Element(resource_id="com.android.systemui:id/faceunlock_view", bounds=(400, 100, 680, 300))]

    # 1) Expired must_finish_by -> raises SessionCutoff("window_cutoff") before calling wake_screen_stealth.
    woke: list[int] = []
    monkeypatch.setattr("robotapp.spaces.wake_screen_stealth", lambda _p, user_id=0, sleep=None: woke.append(user_id))
    drv_expired = _make_driver("youtube", phone=_StubAdbPhone(), must_finish_by=_WALL_OK - timedelta(seconds=5))
    with pytest.raises(SessionCutoff) as cut:
        drv_expired._recover_focus_and_os_overlays(lock_els)
    assert cut.value.reason_code == "window_cutoff"
    assert woke == []

    # 2) Legacy 3-arg wake stub (TypeError on deadline/clock) + keyguard stayed showing -> NonRecoverableStop!
    monkeypatch.setattr("robotapp.spaces._keyguard_showing", lambda _p: True)
    drv_stuck = _make_driver("youtube", phone=_StubAdbPhone(), must_finish_by=_WALL_OK + timedelta(seconds=30))
    with pytest.raises(NonRecoverableStop) as stuck_exc:
        drv_stuck._recover_focus_and_os_overlays(lock_els)
    assert stuck_exc.value.kind == "needs_human"
    assert woke == [11]

    # 3) Unlocked after wake -> clamps sleep & resume deadline to remaining window (0.4 s).
    seen_resume_dl: list[float] = []
    clock = SimClock(start=100.0)
    monkeypatch.setattr("robotapp.spaces._keyguard_showing", lambda _p: False)
    drv_tight = _make_driver(
        "youtube", phone=_StubAdbPhone(), clock=clock, must_finish_by=_WALL_OK + timedelta(seconds=0.4),
    )
    monkeypatch.setattr(drv_tight, "_resume_app_after_vpn", lambda dl: seen_resume_dl.append(dl) or True)
    # 0.4 s remaining: sleep clamps to 0.4 s -> after sleep win_rem_resume <= 0 -> raises SessionCutoff("window_cutoff")!
    with pytest.raises(SessionCutoff) as tight_cut:
        drv_tight._recover_focus_and_os_overlays(lock_els)
    assert tight_cut.value.reason_code == "window_cutoff"
    assert abs((clock.now() - 100.0) - 0.4) < 1e-6


# ---------------------------------------------------------------------------
# 4. H-C12-4: _dismiss_foreign_pip fail-closed & upload_watch active phrases
# ---------------------------------------------------------------------------


def test_h_c12_4_upload_watch_recognizes_sharing_and_posting_to_reels_without_progress_bar() -> None:
    for text in ("Sharing to Reels", "Posting to Reels...", "Uploading video"):
        dump = (
            "Notification Manager:\n"
            f"  NotificationRecord(0x1: pkg=com.instagram.android user=UserHandle{{11}} "
            f"android.title=String ({text}))\n"
        )
        st = parse_upload_notifications(dump, "com.instagram.android", user=11)
        assert st.active is True and st.done is False, f"Expected active for {text!r}"

    done_dump = (
        "Notification Manager:\n"
        "  NotificationRecord(0x2: pkg=com.instagram.android user=UserHandle{11} "
        "android.title=String (Your reel has been shared))\n"
    )
    done_st = parse_upload_notifications(done_dump, "com.instagram.android", user=11)
    assert done_st.active is False and done_st.done is True


def test_h_c12_4_dismiss_foreign_pip_fails_closed_on_empty_dump_and_unsure_journal(tmp_path: Path) -> None:
    mixed = [
        Element(resource_id="com.zhiliaoapp.musically:id/desc", text="clip", bounds=(0, 0, 100, 100)),
        Element(resource_id="com.instagram.android:id/clips_video_container", desc="pip", bounds=(700, 1600, 900, 1900)),
    ]

    # 1) Empty dumpsys notification on AdbPhone -> fail closed (no force_stop).
    phone_empty = _StubAdbPhone(shell_map={"dumpsys notification": ""})
    drv_empty = _make_driver("tiktok", phone=phone_empty)
    assert drv_empty._dismiss_foreign_pip(mixed) is False
    assert phone_empty.stopped == []

    # 2) Truncated/error dumpsys output without Notification Manager / NotificationRecord( -> fail closed.
    phone_err = _StubAdbPhone(shell_map={"dumpsys notification": "Can't find service: notification"})
    drv_err = _make_driver("tiktok", phone=phone_err)
    assert drv_err._dismiss_foreign_pip(mixed) is False
    assert phone_err.stopped == []

    # 3) Active "Sharing to Reels" without numeric bar -> skip force_stop.
    sharing_dump = (
        "Notification Manager:\n"
        "  NotificationRecord(0x9: pkg=com.instagram.android user=UserHandle{11} "
        "android.title=String (Sharing to Reels))\n"
    )
    phone_share = _StubAdbPhone(shell_map={"dumpsys notification": sharing_dump})
    drv_share = _make_driver("tiktok", phone=phone_share)
    assert drv_share._dismiss_foreign_pip(mixed) is False
    assert phone_share.stopped == []

    # 4) Unresolved unsure_after_post in journal -> skip force_stop; once posted -> allow force_stop.
    db_path = tmp_path / "robot.db"
    j = Journal(db_path)
    j.mark("job-ig-1", UNSURE, upload_id="up-1", platform="instagram")
    clean_dump = "Notification Manager:\n  mSoundNotificationKey=null\n"
    phone_j = _StubAdbPhone(shell_map={"dumpsys notification": clean_dump})
    drv_j = _make_driver("tiktok", phone=phone_j, clock=SimClock(start=100.0))
    drv_j.journal_path = db_path  # type: ignore[attr-defined]
    assert drv_j._dismiss_foreign_pip(mixed) is False
    assert phone_j.stopped == []

    j.mark("job-ig-1", POSTED, upload_id="up-1", platform="instagram")
    j.close()
    drv_j2 = _make_driver("tiktok", phone=phone_j, clock=SimClock(start=200.0))
    drv_j2.journal_path = db_path  # type: ignore[attr-defined]
    assert drv_j2._dismiss_foreign_pip(mixed) is True
    assert phone_j.stopped == [("com.instagram.android", 11)]


# ---------------------------------------------------------------------------
# 5. C6 / M-C16-1 / M-C19-1: niche_writes strict non-vtubers guards & YouTube seed wiring
# ---------------------------------------------------------------------------


def test_c6_niche_writes_enforces_engage_after_day1_rng_own_and_live_empty_fail_closed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(BUILD_MODE_ENV, "1")
    like_el = Element(desc="Like video.", resource_id="com.zhiliaoapp.musically:id/ggb", bounds=(900, 1200, 1060, 1360), clickable=True)
    follow_el = Element(desc="Follow creator_x", resource_id="com.zhiliaoapp.musically:id/j40", bounds=(900, 1080, 1060, 1180), clickable=True)
    title_el = Element(text="creator_x", resource_id="com.zhiliaoapp.musically:id/title", bounds=(40, 1800, 400, 1860))

    class _Scr:
        def __init__(self, els: list[Element]) -> None:
            self.els = list(els)
            self.taps: list[Element] = []

        def size(self):
            return (1080, 2460)

        def elements(self):
            return list(self.els)

        def tap(self, el: Element):
            self.taps.append(el)

    scr = _Scr([title_el, like_el, follow_el])
    drv = _make_driver("tiktok", screen=scr, brand_id="real_brand", day_index=1, account_handle="my_brand_acct")
    drv.begin_item("niche", est_len_s=20.0, len_src="ui")
    drv.item["watched_s"] = 18.0
    drv.watch_s = 18.0  # < engage_after_s (180.0)
    worker = SimpleNamespace(
        driver=drv,
        screen=scr,
        spec=drv.spec,
        _extract_meta=lambda els: (next((e.text for e in els if e.resource_id.endswith(":id/title")), ""), "#vtuber"),
    )

    # Real brand blocked before engage_after_s even on first write.
    assert maybe_like_current_niche_item(worker, [], target_id="t1", author_handle="creator_x", prob=1.0) is False
    # Past engage_after_s, Day-1 follow STILL blocked on real brand!
    drv.watch_s = 200.0
    assert maybe_follow_inline_niche_creator(worker, [], author_handle="creator_x", prob=1.0) is False
    # Past engage_after_s, RNG >= prob STILL honored on FIRST like (likes == 0) for real brand!
    drv.rng = SimpleNamespace(random=lambda: 0.99)  # type: ignore[assignment]
    assert maybe_like_current_niche_item(worker, [], target_id="t1", author_handle="creator_x", prob=0.50) is False
    # Own account blocked on like!
    drv.rng = SimpleNamespace(random=lambda: 0.01)  # type: ignore[assignment]
    assert maybe_like_current_niche_item(worker, [], target_id="t_own", author_handle="my_brand_acct", prob=1.0) is False
    assert scr.taps == []

    # Live screen returning ONLY SystemUI elements (filtered -> []) MUST NOT fall back to stale elements!
    seen_raw: list[list[Element] | None] = []
    scr_sys = _Scr([Element(resource_id="com.android.systemui:id/statusBar", bounds=(0, 0, 1080, 80))])
    worker_sys = SimpleNamespace(driver=drv, screen=scr_sys, spec=drv.spec)
    drv.check_environment = lambda els=None: seen_raw.append(els)  # type: ignore[method-assign]
    cur, is_live = _read_live_write_elements(worker_sys, [title_el, like_el], "tiktok")
    assert cur == [] and is_live is False
    assert seen_raw and any(e.resource_id == "com.android.systemui:id/statusBar" for e in (seen_raw[0] or []))


def test_c6_youtube_seed_watch_loops_invoke_niche_writes_on_full_watch(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    monkeypatch.setenv(BUILD_MODE_ENV, "1")
    phone = FakePhone(guard=fake_warmup_guard())
    phone.expected_model = "Infinix_X6815D"
    phone._vtubers_build_probe = {
        "build_probe": True,
        "brand_id": "a3fbbea9b9fb493bb1473577aa94ad95",
        "user": 11,
        "app": "youtube",
        "handle": "vtubersclips90",
    }
    shorts_els = [
        Element(resource_id="com.google.android.youtube:id/reel_watch_fragment_root", bounds=(0, 108, 1080, 2196)),
        Element(desc="Pause video", resource_id="com.google.android.youtube:id/reel_play_pause_button", bounds=(440, 1050, 640, 1250), clickable=True),
        Element(text="@hololiveEnglish", bounds=(40, 1780, 480, 1840)),
        Element(text="Hololive EN karaoke clip #hololive #vtuber", bounds=(40, 1850, 860, 1940)),
        Element(desc="Like this video", bounds=(920, 1300, 1040, 1420), clickable=True),
        Element(desc="Remix", bounds=(920, 1760, 1040, 1880), clickable=True),
        Element(text="Subscribe", desc="Subscribe to hololive English", bounds=(500, 1780, 740, 1840), clickable=True),
    ]
    channel_els = [
        Element(desc="Shorts", bounds=(200, 600, 400, 680), clickable=True, selected=True),
        Element(desc="Hololive EN karaoke clip - play Short", bounds=(40, 720, 380, 1300), clickable=True),
    ]

    class _YtSeedScr:
        def __init__(self) -> None:
            self.state = "channel"
            self.tapped: list[str] = []

        def size(self):
            return (1080, 2460)

        def elements(self, *, force_ocr: bool = False):
            return list(channel_els if self.state == "channel" else shorts_els)

        def tap(self, el: Element):
            self.tapped.append(el.text or el.desc)
            if "play Short" in (el.desc or ""):
                self.state = "player"

        def press_back(self):
            self.state = "channel"

    scr = _YtSeedScr()
    clock = SimClock(start=100.0)
    spec = build_vtubers_spec("youtube", watch_time_s=300, test_mode=True)
    spec.targets["likes"] = 2
    spec.targets["subscribes"] = 2
    drv = WarmupSessionDriver(
        spec, phone, scr, lambda _e: None, clock=clock.now, sleep=clock.sleep,
        wall_clock=lambda: _WALL_OK + timedelta(seconds=clock.now() - 100.0),
    )
    yt = YouTubeWarmup(drv)
    watched = yt._watch_seed_channel("hololiveenglish", "hololive English", clock.now() + 120.0, max_long=0)
    assert watched >= 1
    assert drv.likes == 1
    assert drv.subscribes == 1

    # Also verify _watch_seed_channel_long_session writes when allow_writes=True (and skips when allow_writes=False).
    scr_long = _YtSeedScr()
    drv_long = WarmupSessionDriver(
        spec, phone, scr_long, lambda _e: None, clock=clock.now, sleep=clock.sleep,
        wall_clock=lambda: _WALL_OK + timedelta(seconds=clock.now() - 100.0),
    )
    drv_long.nsf2_long_session = True  # type: ignore[attr-defined]
    drv_long.allow_writes = True  # type: ignore[attr-defined]
    yt_long = YouTubeWarmup(drv_long)
    assert yt_long._watch_seed_channel_long_session("hololiveenglish", "hololive English", clock.now() + 120.0) >= 1
    assert drv_long.likes == 1 and drv_long.subscribes == 1


# ---------------------------------------------------------------------------
# 6. H-C12-4 / H-N2: first_post.refresh_feed_tab strict _in_target_app & launcher exit
# ---------------------------------------------------------------------------


def test_h_c12_4_refresh_feed_tab_fails_closed_on_empty_or_wrong_user_and_checks_env_on_launcher() -> None:
    tab = Element(text="Home", desc="Home", resource_id="com.zhiliaoapp.musically:id/nav_home", bounds=(0, 2190, 216, 2330), clickable=True)
    sys_bar = Element(resource_id="com.android.systemui:id/status_bar", bounds=(0, 0, 1080, 80))

    class _Scr:
        def __init__(self, els: list[Element]) -> None:
            self.els = els
            self.taps: list[Element] = []
            self.backs = 0

        def size(self):
            return (1080, 2460)

        def elements(self):
            return list(self.els)

        def tap(self, el: Element):
            self.taps.append(el)

        def press_back(self):
            self.backs += 1

    # 1) Empty pkg on AdbPhone after _back_to_feed -> fail closed (False, 0 taps).
    phone_empty = _StubAdbPhone(fore=("", 11))
    scr1 = _Scr([sys_bar, tab])
    drv1 = _make_driver("tiktok", phone=phone_empty, screen=scr1)
    w1 = SimpleNamespace(driver=drv1, screen=scr1, spec=drv1.spec, package="com.zhiliaoapp.musically", poster=SimpleNamespace(_back_to_feed=lambda: None))
    assert refresh_feed_tab(w1, wait_s=0.1) is False
    assert scr1.taps == []

    # 2) Wrong user (0 != 11) on AdbPhone -> fail closed (False, 0 taps).
    phone_u0 = _StubAdbPhone(fore=("com.zhiliaoapp.musically", 0))
    scr2 = _Scr([sys_bar, tab])
    drv2 = _make_driver("tiktok", phone=phone_u0, screen=scr2, user=11)
    w2 = SimpleNamespace(driver=drv2, screen=scr2, spec=drv2.spec, package="com.zhiliaoapp.musically", poster=SimpleNamespace(_back_to_feed=lambda: None))
    assert refresh_feed_tab(w2, wait_s=0.1) is False
    assert scr2.taps == []

    # 3) Back exits to Launcher -> calls check_environment(unfiltered raw) before returning False.
    launcher_els = [Element(resource_id="com.transsion.XOSLauncher:id/workspace", bounds=(0, 0, 1080, 2460))]
    in_app_no_tab = [sys_bar, Element(text="Settings", bounds=(100, 300, 400, 380))]
    phone_exit = _StubAdbPhone(fore=("com.instagram.android", 11))
    scr3 = _Scr(in_app_no_tab)

    def _back_to_launcher():
        scr3.backs += 1
        phone_exit._fore = ("com.transsion.XOSLauncher", 11)
        scr3.els = list(launcher_els)

    scr3.press_back = _back_to_launcher  # type: ignore[method-assign]
    env_seen: list[list[Element] | None] = []
    drv3 = _make_driver("instagram", phone=phone_exit, screen=scr3, user=11)
    drv3.check_environment = lambda els=None: env_seen.append(els)  # type: ignore[method-assign]
    w3 = SimpleNamespace(driver=drv3, screen=scr3, spec=drv3.spec, package="com.instagram.android", poster=SimpleNamespace(_back_to_feed=lambda: None))
    assert refresh_feed_tab(w3, wait_s=0.1) is False
    assert any(
        els is not None and any(e.resource_id == "com.transsion.XOSLauncher:id/workspace" for e in els)
        for els in env_seen
    )
    assert any(
        els is not None and any(e.resource_id == "com.android.systemui:id/status_bar" for e in els)
        for els in env_seen
    )


# ---------------------------------------------------------------------------
# 7. C10 & H-C12-2: TikTok & Instagram fatal stop propagation
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "exc_factory",
    [
        lambda: OutsideWindow("blackout"),
        lambda: LockHeld("lock held"),
        lambda: AdbLinkLostError(["adb"], 1, "offline"),
        lambda: NonRecoverableStop("captcha", scope="brand", kind="captcha"),
        lambda: NeedsHuman("2fa"),
    ],
)
def test_c10_tiktok_and_instagram_propagate_fatal_stops(exc_factory) -> None:
    # 1) TikTok._enter_search_and_submit must re-raise fatal stop WITHOUT falling back to adb input text.
    shell_calls: list[str] = []
    phone = FakePhone(guard=fake_warmup_guard())
    phone.shell = lambda cmd, timeout=60: shell_calls.append(cmd) or ""  # type: ignore[method-assign]
    search_box = Element(resource_id="com.zhiliaoapp.musically:id/i3_", bounds=(120, 120, 800, 210), clickable=True)

    class _FatalTypeScreen:
        def size(self):
            return (1080, 2460)

        def elements(self):
            return [search_box]

        def tap(self, _el):
            pass

        def type_text(self, _text: str, index: int = 0):
            raise exc_factory()

    drv_tt = _make_driver(
        "tiktok",
        phone=phone,
        screen=_FatalTypeScreen(),
        brand_id="a3fbbea9b9fb493bb1473577aa94ad95",
        account_handle="vtubersclips70",
    )
    tt = TikTokWarmup(drv_tt)
    with pytest.raises(type(exc_factory())):
        tt._enter_search_and_submit("hololive")
    assert not any("input text" in c for c in shell_calls)

    # 2) TikTok._in_tiktok_app must re-raise fatal stop.
    phone.fore_app = lambda: (_ for _ in ()).throw(exc_factory())  # type: ignore[method-assign]
    with pytest.raises(type(exc_factory())):
        tt._in_tiktok_app()

    # 3) TikTok.run() and Instagram.run() must re-raise fatal stops (never convert to outcome="failed").
    tt.poster._open = lambda: (_ for _ in ()).throw(exc_factory())  # type: ignore[method-assign]
    with pytest.raises(type(exc_factory())):
        tt.run()

    drv_ig = _make_driver(
        "instagram",
        brand_id="a3fbbea9b9fb493bb1473577aa94ad95",
        account_handle="horalixscripts8",
    )
    ig = InstagramWarmup(drv_ig)
    ig.poster._open = lambda: (_ for _ in ()).throw(exc_factory())  # type: ignore[method-assign]
    with pytest.raises(type(exc_factory())):
        ig.run()


# ---------------------------------------------------------------------------
# 8. C8: Instagram expanded pre-enrich ad/LIVE check & raw_elements=els forwarding
# ---------------------------------------------------------------------------


def test_c8_instagram_pre_enrich_blocks_ads_and_live_and_passes_raw_elements(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen_calls: list[dict[str, Any]] = []

    def _spy_enrich(platform, screen, elements, **kwargs):
        seen_calls.append({"platform": platform, "elements": elements, "raw_elements": kwargs.get("raw_elements")})
        return feed_enrich.EnrichedFeedResult(
            elements=elements,
            creator=kwargs.get("creator", ""),
            caption=kwargs.get("caption", ""),
            signals=feed_enrich.extract_niche_signals(platform, elements, creator=kwargs.get("creator", ""), caption=kwargs.get("caption", "")),
            reason="niche_keyword:vtuber",
            source="initial",
        )

    monkeypatch.setattr(ig_mod, "enrich_feed_niche", _spy_enrich)

    sys_el = Element(resource_id="com.android.systemui:id/statusBar", bounds=(0, 0, 1080, 80))

    def _reel(author: str, caption: str, extra: list[Element] | None = None) -> list[Element]:
        return [
            sys_el,
            Element(resource_id="com.instagram.android:id/clips_author_username", text=author, bounds=(120, 1880, 500, 1940)),
            Element(resource_id="com.instagram.android:id/clips_caption_text", text=caption, bounds=(40, 1960, 900, 2060)),
            *(extra or []),
        ]

    frames = iter([
        _reel("brand_a", "Check this out", [Element(text="Paid partnership with Acme", bounds=(40, 1820, 500, 1860))]),
        _reel("brand_b", "Sale", [Element(text="Advertisement", bounds=(40, 1820, 300, 1860))]),
        _reel("brand_c", "Deal", [Element(text="Promoted", bounds=(40, 1820, 300, 1860))]),
        _reel("streamer_live", "Hanging out", [Element(text="LIVE", bounds=(40, 120, 140, 170))]),
        _reel("hololiveproduction_en", "Hololive EN live stage #vtuber"),
        _reel("hololiveproduction_en", "Hololive EN live stage #vtuber"),
    ])

    class _IgScr:
        def size(self):
            return (1080, 2460)

        def elements(self):
            return next(frames, _reel("hololiveproduction_en", "Hololive EN live stage #vtuber"))

    drv = _make_driver("instagram", screen=_IgScr(), watch_time_s=5, test_mode=True)
    drv.check_environment = lambda *_a, **_k: None  # type: ignore[method-assign]
    drv.swipe_next_feed_item = lambda: None  # type: ignore[method-assign]
    drv.maybe_scroll_back = lambda: False  # type: ignore[method-assign]

    def _watch(s: float) -> float:
        drv.watch_s += float(s)
        return float(s)

    drv.watch_slice_loop = _watch  # type: ignore[method-assign]
    ig = InstagramWarmup(drv)
    ig._reels_loop()

    # Only the real VTuber clip (NOT Paid partnership / Advertisement / Promoted / LIVE) reaches enrich_feed_niche!
    assert len(seen_calls) == 1
    assert seen_calls[0]["raw_elements"] is not None
    assert any(e.resource_id == "com.android.systemui:id/statusBar" for e in seen_calls[0]["raw_elements"])
    assert not any(e.resource_id == "com.android.systemui:id/statusBar" for e in seen_calls[0]["elements"])


# ---------------------------------------------------------------------------
# 9. C11: YouTube blank-grid recovery emits seed_profile & ONLY seed_watch
# ---------------------------------------------------------------------------


def test_c11_youtube_blank_grid_recovery_emits_seed_profile_and_only_seed_watch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    events: list[dict[str, Any]] = []
    shorts_els = [
        Element(resource_id="com.google.android.youtube:id/reel_watch_fragment_root", bounds=(0, 108, 1080, 2196)),
        Element(desc="Pause video", resource_id="com.google.android.youtube:id/reel_play_pause_button", bounds=(440, 1050, 640, 1250), clickable=True),
        Element(text="@hololiveEnglish", bounds=(40, 1780, 500, 1840)),
        Element(text="Hololive EN clip #hololive #vtuber", bounds=(40, 1850, 860, 1940)),
        Element(desc="Like this video", bounds=(920, 1300, 1040, 1420), clickable=True),
        Element(desc="Remix", bounds=(920, 1760, 1040, 1880), clickable=True),
    ]

    class _Scr:
        def size(self):
            return (1080, 2460)

        def elements(self, *, force_ocr: bool = False):
            return list(shorts_els)

    clock = SimClock(start=100.0)
    spec = build_vtubers_spec("youtube", watch_time_s=60, test_mode=True)
    drv = WarmupSessionDriver(
        spec, FakePhone(guard=fake_warmup_guard()), _Scr(), events.append,
        clock=clock.now, sleep=clock.sleep,
        wall_clock=lambda: _WALL_OK + timedelta(seconds=clock.now() - 100.0),
    )
    yt = YouTubeWarmup(drv)
    monkeypatch.setattr("robotapp.warmup.youtube_route.is_blank_litho_shorts_grid", lambda *_a, **_k: True)
    monkeypatch.setattr(
        "robotapp.warmup.youtube_route.recover_from_blank_shorts_grid",
        lambda *_a, **_k: GuardedRecoveryResult(
            ok=True,
            reason="shorts_player_verified",
            route_kind="shorts_shelf",
            backed_out=True,
            verified_handle="hololiveenglish",
            target_tapped=True,
            player_verified=True,
            search_credit=True,
            playable_tiles=1,
        ),
    )

    assert yt._recover_blank_shorts_grid_and_watch("hololive") is True
    profiles = [e for e in events if e.get("t") == "seed_profile"]
    watches = [e for e in events if e.get("t") == "seed_watch"]
    stream_items = [e for e in events if e.get("t") == "search_stream_item"]
    assert len(profiles) == 1
    assert profiles[0]["ok"] is True and profiles[0]["wrong_profile"] is False
    assert profiles[0]["expected"] == "hololiveenglish" and profiles[0]["actual"] == "hololiveenglish"
    assert len(watches) >= 1
    assert stream_items == []


# ---------------------------------------------------------------------------
# 10. C12: YouTubeWarmup.run verifies spec.account_handle
# ---------------------------------------------------------------------------


def test_c12_youtube_run_verifies_account_handle_and_fails_closed_on_wrong_or_unreadable_adb(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 1) Wrong handle read -> fail-closed NonRecoverableStop(kind="wrong_account") with 0 watch_s
    drv1 = _make_driver(
        "youtube",
        brand_id="a3fbbea9b9fb493bb1473577aa94ad95",
        account_handle="vtubersclips90",
        watch_time_s=60,
        test_mode=True,
    )
    drv1.phone.active_user = 11
    yt1 = YouTubeWarmup(drv1)
    monkeypatch.setattr(yt1.poster, "_open", lambda: None)
    monkeypatch.setattr(yt1, "_read_you_channel_and_handle", lambda: ("Wrong Channel", "@wrongaccount"))
    with pytest.raises(NonRecoverableStop) as exc1:
        yt1.run()
    assert exc1.value.kind == "wrong_account"
    assert drv1.watch_s == 0

    # 2) Unreadable handle + non-matching channel on real AdbPhone -> fail closed with wrong_account!
    drv2 = _make_driver(
        "youtube",
        phone=_StubAdbPhone(shell_map={"get-current-user": "11"}),
        brand_id="a3fbbea9b9fb493bb1473577aa94ad95",
        account_handle="vtubersclips90",
        watch_time_s=60,
        test_mode=True,
    )
    yt2 = YouTubeWarmup(drv2)
    monkeypatch.setattr(yt2.poster, "_open", lambda: None)
    monkeypatch.setattr(yt2, "_read_you_channel_and_handle", lambda: ("Random Other Channel", None))
    with pytest.raises(NonRecoverableStop) as exc2:
        yt2.run()
    assert exc2.value.kind == "wrong_account"
    assert drv2.watch_s == 0

    # 3) Matching handle -> succeeds cleanly (watch_time_s=0 fast path).
    drv3 = _make_driver(
        "youtube",
        phone=_StubAdbPhone(shell_map={"get-current-user": "11"}),
        brand_id="a3fbbea9b9fb493bb1473577aa94ad95",
        account_handle="vtubersclips90",
        watch_time_s=0,
        test_mode=True,
    )
    yt3 = YouTubeWarmup(drv3)
    monkeypatch.setattr(yt3.poster, "_open", lambda: None)
    monkeypatch.setattr(yt3, "_read_you_channel_and_handle", lambda: ("VTubers Clips", "@vtubersclips90"))
    res3 = yt3.run()
    assert res3.outcome == "done" and res3.handle == "@vtubersclips90"


# ---------------------------------------------------------------------------
# 11. H-C12-3: _open_channel_filter checks env, deadline, tight GMS, & Help after Search filters
# ---------------------------------------------------------------------------


def test_h_c12_3_open_channel_filter_enforces_deadline_env_and_help_after_search_filters() -> None:
    res_screen = [
        Element(text="hololive", resource_id="com.google.android.youtube:id/search_query", bounds=(168, 132, 672, 228), clickable=True),
        Element(desc="More options", bounds=(960, 108, 1080, 252), clickable=True),
    ]
    menu_screen = [
        Element(text="Search filters", bounds=(528, 147, 1020, 212), clickable=True),
        Element(text="Help & feedback", bounds=(528, 291, 1020, 356), clickable=True),
    ]
    gms_help = [
        Element(resource_id="com.google.android.gms:id/gh_help_toolbar_text", desc="Help", bounds=(168, 167, 287, 240)),
    ]

    # Case A: Expired deadline stops immediately with 0 taps.
    class _QueueScr:
        def __init__(self, states: list[list[Element]]) -> None:
            self._queue = list(states)
            self._cur = self._queue.pop(0)
            self.taps: list[str] = []
            self.backs = 0

        def size(self):
            return (1080, 2460)

        def elements(self, *, force_ocr: bool = False):
            return list(self._cur)

        def tap(self, el: Element):
            self.taps.append(el.text or el.desc)
            if self._queue:
                self._cur = self._queue.pop(0)

        def press_back(self):
            self.backs += 1
            if self._queue:
                self._cur = self._queue.pop(0)

    clock_exp = SimClock(start=100.0)
    scr_exp = _QueueScr([res_screen])
    drv_exp = _make_driver("youtube", screen=scr_exp, clock=clock_exp)
    yt_exp = YouTubeWarmup(drv_exp)
    assert yt_exp._open_channel_filter(res_screen, 2460, deadline=clock_exp.now() - 1.0) is False
    assert scr_exp.taps == []

    # Case B: Tapping "Search filters" accidentally opens GMS Help (gh_*) -> backs out cleanly and returns False.
    clock_gh = SimClock(start=100.0)
    scr_gh = _QueueScr([res_screen, menu_screen, gms_help, res_screen])
    drv_gh = _make_driver("youtube", screen=scr_gh, clock=clock_gh)
    drv_gh.app_package = ""  # Exercise _open_channel_filter's own Help back-out handler directly.
    env_calls: list[list[Element] | None] = []
    drv_gh.check_environment = lambda els=None: env_calls.append(els)  # type: ignore[method-assign]
    yt_gh = YouTubeWarmup(drv_gh)
    assert yt_gh._open_channel_filter(res_screen, 2460, deadline=clock_gh.now() + 60.0) is False
    assert scr_gh.backs >= 1
    assert len(env_calls) >= 2
    assert any(
        els is not None and any(e.resource_id == "com.google.android.gms:id/gh_help_toolbar_text" for e in els)
        for els in env_calls
    )

    # Case C: Non-help GMS screen (e.g. com.google.android.gms:id/signin_button) is NOT treated as Help & feedback.
    gms_signin = [
        Element(resource_id="com.google.android.gms:id/signin_button", text="Sign in", bounds=(200, 800, 880, 920)),
    ]
    clock_si = SimClock(start=100.0)
    scr_si = _QueueScr([res_screen, gms_signin])
    drv_si = _make_driver("youtube", screen=scr_si, clock=clock_si)
    drv_si.app_package = ""
    yt_si = YouTubeWarmup(drv_si)
    assert yt_si._open_channel_filter(res_screen, 2460, deadline=clock_si.now() + 60.0) is False
    # Must not enter the GMS Help retry branch (only Back cleanup after filters_btn is None).
    assert scr_si.taps == ["More options"]


def test_c12_read_you_channel_never_overwrites_confirmed_wrong_handle_and_adb_requires_handle(monkeypatch) -> None:
    # 1. _read_you_channel_and_handle: View channel shows confirmed wrong a11y @wrongaccount;
    #    poisoned You-tab OCR mentioning @vtubersclips90 MUST NOT overwrite it!
    you_els = [
        Element(text="Wrong Channel", bounds=(40, 200, 400, 260)),
        Element(text="View channel", bounds=(40, 340, 320, 400), clickable=True),
        Element(desc="Home", bounds=(0, 2220, 270, 2400), clickable=True),
    ]
    channel_wrong = [
        Element(text="Edit channel", bounds=(700, 900, 950, 960)),
        Element(text="@wrongaccount", bounds=(100, 300, 500, 360)),
    ]
    you_poison_ocr = [
        *you_els,
        Element(text="collab @vtubersclips90", resource_id="vision:ocr", bounds=(40, 280, 600, 330)),
    ]
    nav = {"page": "you"}

    class _YTScreen:
        def size(self):
            return (1080, 2460)

        def elements(self, *, force_ocr: bool = False):
            if nav["page"] == "channel":
                return list(channel_wrong)
            return list(you_poison_ocr if force_ocr else you_els)

        def tap(self, el: Element):
            if el.says("View channel"):
                nav["page"] = "channel"

        def press_back(self):
            nav["page"] = "you"

    drv = _make_driver("youtube", screen=_YTScreen(), account_handle="vtubersclips90", watch_time_s=0)
    yt = YouTubeWarmup(drv)
    monkeypatch.setattr(yt.poster, "_open_you", lambda: None)
    monkeypatch.setattr(yt.poster, "_channel_in", lambda _e, _h: "Wrong Channel")
    monkeypatch.setattr(yt.poster, "_clear_dialog", lambda _e: False)
    monkeypatch.setattr(yt.poster, "_back_to_feed", lambda: None)
    monkeypatch.setattr(
        yt,
        "_with_optional_ocr",
        lambda fn: (fn(channel_wrong if nav["page"] == "channel" else you_poison_ocr), [], True),
    )
    ch, handle = yt._read_you_channel_and_handle()
    assert ch == "Wrong Channel"
    assert handle == "@wrongaccount"

    # 2. On live AdbPhone, unreadable yt_handle=None MUST fail closed even if display channel name equals want_h.
    drv_adb = _make_driver(
        "youtube",
        phone=_StubAdbPhone(shell_map={"get-current-user": "11"}),
        brand_id="a3fbbea9b9fb493bb1473577aa94ad95",
        account_handle="vtubersclips90",
        watch_time_s=0,
        test_mode=True,
    )
    yt_adb = YouTubeWarmup(drv_adb)
    monkeypatch.setattr(yt_adb.poster, "_open", lambda: None)
    monkeypatch.setattr(yt_adb, "_read_you_channel_and_handle", lambda: ("vtubersclips90", None))
    with pytest.raises(NonRecoverableStop) as exc_adb:
        yt_adb.run()
    assert exc_adb.value.kind == "wrong_account"


def test_h_c17_1_search_stream_passes_unfiltered_raw_elements_to_check_environment() -> None:
    from robotapp.warmup.search_stream import run_search_stream

    pin_els = [
        Element(resource_id="com.android.systemui:id/keyguard_pin_view", bounds=(0, 0, 1080, 2460)),
    ]

    class _PinScreen:
        def size(self):
            return (1080, 2460)

        def elements(self, *, force_ocr: bool = False):
            return list(pin_els)

    drv = _make_driver("tiktok", screen=_PinScreen(), watch_time_s=60, test_mode=True)
    drv.app_package = "com.zhiliaoapp.musically"
    drv.spec.search_queries = ["hololive"]
    with pytest.raises(NonRecoverableStop):
        run_search_stream(
            drv,
            open_grid=lambda _q: True,
            read_tiles=lambda els: [],
            metadata=lambda els: ("", ""),
            like_button=lambda els: None,
        )

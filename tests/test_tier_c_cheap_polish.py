"""Adversarial regression tests for Tier C cheap polish & residual safety items."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

import robotapp.cli as cli
import robotapp.spaces as spaces
import robotapp.warmup.nichebench as bench
from robotapp.adb import AdbPhone
from robotapp.config import Settings
from robotapp.errors import NonRecoverableStop
from robotapp.fake import FakePhone, fake_warmup_guard
from robotapp.human import Humanizer
from robotapp.ui import Element, U2Screen
from robotapp.warmup.base import SessionCutoff, WarmupSessionDriver
from robotapp.warmup.niche_writes import (
    _author_matches,
    _find_like_control,
    maybe_follow_inline_niche_creator,
    maybe_like_current_niche_item,
)
from robotapp.warmup.replay_screen import SimClock, build_vtubers_spec
from robotapp.warmup.youtube import YouTubeWarmup
from robotapp.window import BUILD_MODE_ENV, LockHeld, WIB


def _make_vtubers_phone(app: str = "tiktok", handle: str = "vtubersclips70") -> FakePhone:
    phone = FakePhone(guard=fake_warmup_guard())
    phone.expected_model = "Infinix_X6815D"
    phone._vtubers_build_probe = {
        "build_probe": True,
        "brand_id": "a3fbbea9b9fb493bb1473577aa94ad95",
        "user": 11,
        "app": app,
        "handle": handle,
    }
    return phone


# ---------------------------------------------------------------------------
# M-C19-1: nichebench write_author prefers primary handle + YT like control safety
# ---------------------------------------------------------------------------

def test_mc19_1_sample_probe_feed_passes_primary_handle_over_display_name_for_writes(monkeypatch) -> None:
    """When TikTok exposes both display name (:id/title) and @handle, writes must prefer primary_handle."""
    seen_like_authors: list[str] = []
    seen_follow_authors: list[str] = []

    monkeypatch.setattr(
        "robotapp.warmup.niche_writes.maybe_like_current_niche_item",
        lambda _w, _els, **kw: seen_like_authors.append(kw.get("author_handle", "")) or False,
    )
    monkeypatch.setattr(
        "robotapp.warmup.niche_writes.maybe_follow_inline_niche_creator",
        lambda _w, _els, **kw: seen_follow_authors.append(kw.get("author_handle", "")) or False,
    )

    els = [
        Element(text="For You", resource_id="com.zhiliaoapp.musically:id/fy", bounds=(400, 120, 680, 200), selected=True),
        Element(text="Koseki Bijou Clips", resource_id="com.zhiliaoapp.musically:id/title", bounds=(40, 1800, 520, 1860)),
        Element(desc="Sound: original sound - kosekibijou_ch by Koseki Bijou Clips", resource_id="com.zhiliaoapp.musically:id/psc", bounds=(900, 1900, 1040, 2040)),
        Element(text="#hololive #vtuber", resource_id="com.zhiliaoapp.musically:id/desc", bounds=(40, 1870, 820, 1960)),
        Element(desc="Like video. 120 likes", resource_id="com.zhiliaoapp.musically:id/ggb", bounds=(900, 1200, 1060, 1360), clickable=True),
        Element(desc="Share video", resource_id="com.zhiliaoapp.musically:id/ggb", bounds=(900, 1700, 1060, 1860), clickable=True),
        Element(desc="Comment", resource_id="com.zhiliaoapp.musically:id/c1", bounds=(900, 1450, 1060, 1610), clickable=True),
    ]

    class _Scr:
        def size(self):
            return (1080, 2460)

        def elements(self):
            return list(els)

        def tap(self, *_a, **_k):
            pass

        def tap_xy(self, *_a, **_k):
            pass

        def swipe_curve(self, *_a, **_k):
            pass

    scr = _Scr()
    phone = FakePhone(guard=fake_warmup_guard())
    spec = build_vtubers_spec("tiktok", watch_time_s=600)
    clock = SimClock(start=100.0)
    drv = WarmupSessionDriver(spec, phone, scr, lambda _ev: None, clock=clock.now, sleep=clock.sleep)
    def _watch_stub(*_a, **_k):
        drv.begin_item("niche", est_len_s=15.0, len_src="ui")
        return (15.0, True)

    drv.watch_niche_item = _watch_stub  # type: ignore[method-assign]

    worker = SimpleNamespace(
        driver=drv,
        screen=scr,
        spec=spec,
        poster=SimpleNamespace(_back_to_feed=lambda: None),
        _on_foryou=lambda _e: True,
        _tiktok_live_kind=lambda _e: "",
        _is_ad_or_live=lambda _e: False,
        _extract_meta=lambda _e: ("Koseki Bijou Clips", "@kosekibijou #hololive #vtuber"),
    )
    res = bench.CaseResult(name="c", app="tiktok", kind="live")
    bench.sample_probe_feed(
        worker,
        res,
        limit=1,
        deadline=datetime(2026, 12, 17, 7, 0, tzinfo=WIB),
        now=lambda: datetime(2026, 12, 17, 6, 0, tzinfo=WIB),
        watch_niche=True,
    )
    assert seen_like_authors == ["kosekibijou_ch"]
    assert seen_follow_authors == ["kosekibijou_ch"]


def test_mc19_1_youtube_find_like_control_ignores_non_clickable_and_caption_like() -> None:
    non_clickable = Element(text="Like", desc="Like this video", bounds=(920, 1200, 1040, 1320), clickable=False)
    caption_like = Element(
        text="Like this video if you love hololive!",
        resource_id="com.google.android.youtube:id/video_title",
        bounds=(40, 1850, 860, 1940),
        clickable=True,
    )
    btn, already = _find_like_control(SimpleNamespace(), [non_clickable, caption_like], "youtube", 1080)
    assert btn is None and already is False


# ---------------------------------------------------------------------------
# M-C16-1: _author_matches fails closed on empty live handle + ad/LIVE block
# ---------------------------------------------------------------------------

def test_mc16_1_author_matches_fails_closed_when_live_author_empty(monkeypatch) -> None:
    assert _author_matches("kureijiollie", "") is False
    assert _author_matches("", "kureijiollie") is False
    assert _author_matches("", "") is False
    assert _author_matches("@kureijiollie", "kureijiollie") is True

    monkeypatch.setenv(BUILD_MODE_ENV, "1")
    clock = SimClock(start=200.0)
    phone = _make_vtubers_phone("instagram", "horalixscripts8")
    # Handleless screen (e.g., overlay / ad without verified creator handle) must NEVER be liked or followed.
    ad_els = [
        Element(text="Sponsored", bounds=(40, 1800, 300, 1850)),
        Element(desc="Like", resource_id="com.instagram.android:id/like_button", bounds=(924, 940, 1056, 1072), clickable=True),
        Element(text="Follow", resource_id="com.instagram.android:id/inline_follow_button", bounds=(665, 1901, 868, 1987), clickable=True),
    ]
    taps: list[tuple[int, int]] = []
    scr = SimpleNamespace(
        size=lambda: (1080, 2460),
        elements=lambda: list(ad_els),
        tap_xy=lambda x, y, **_k: taps.append((x, y)),
        human=Humanizer(),
    )
    spec = build_vtubers_spec("instagram", watch_time_s=600)
    spec.targets["likes"] = 5
    spec.targets["follows"] = 3
    drv = bench.ProbeDriver(
        spec, phone, scr, lambda _e: None, verify=lambda: None, allow_writes=True, clock=clock.now, sleep=clock.sleep,
    )
    worker = SimpleNamespace(
        driver=drv,
        screen=scr,
        spec=spec,
        _action_blocked=lambda _e: False,
        _find_rail=lambda els, w, keys: next(
            (e for e in els if e.resource_id.endswith(":id/like_button") and (e.desc or "").lower() in keys),
            None,
        ),
    )
    drv.begin_item("niche", est_len_s=20.0, len_src="ui")
    drv.item["watched_s"] = 18.0
    drv.watch_s = 18.0
    assert maybe_like_current_niche_item(worker, ad_els, target_id="in:holo:ad", author_handle="kureijiollie", caption="#vtuber") is False
    assert maybe_follow_inline_niche_creator(worker, ad_els, author_handle="kureijiollie") is False
    assert taps == []


# ---------------------------------------------------------------------------
# M-C15-1: U2Screen._tap_u2_field and _write_with_self_heal propagate fatal stops
# ---------------------------------------------------------------------------

def test_mc15_1_u2screen_tap_field_and_write_self_heal_propagate_session_cutoff() -> None:
    screen = object.__new__(U2Screen)
    screen.guard = fake_warmup_guard()
    screen._ime_was_changed = False
    screen._restore_ime_after_send_keys = lambda: None  # type: ignore[method-assign]
    screen._invalidate_frame_cache = lambda: None  # type: ignore[method-assign]

    # 1. _tap_u2_field must propagate SessionCutoff instead of swallowing in except Exception: pass
    screen.tap_xy = lambda *_a, **_k: (_ for _ in ()).throw(SessionCutoff("window_cutoff", "cutoff"))  # type: ignore[method-assign]
    field = SimpleNamespace(info={"visibleBounds": {"left": 10, "top": 10, "right": 200, "bottom": 80}})
    with pytest.raises(SessionCutoff):
        screen._tap_u2_field(field)

    # 2. _tap_u2_field fallback click_fn must also propagate SessionCutoff
    field_click = SimpleNamespace(
        info={},
        click=lambda: (_ for _ in ()).throw(SessionCutoff("window_cutoff", "cutoff on click")),
    )
    with pytest.raises(SessionCutoff):
        screen._tap_u2_field(field_click)

    # 3. _write_with_self_heal TimeoutError recovery must propagate SessionCutoff from set_text
    class _Dev:
        def __call__(self, **_kw):
            return SimpleNamespace(exists=True, clear_text=lambda: None)

        def send_keys(self, _text: str) -> None:
            raise TimeoutError("send_keys stalled")

    screen.device = _Dev()
    screen._editable = lambda _idx: SimpleNamespace(set_text=lambda _t: (_ for _ in ()).throw(RuntimeError("fallback")))  # type: ignore[method-assign]
    screen._stream_keystrokes = lambda *_a: (_ for _ in ()).throw(RuntimeError("stream fail"))  # type: ignore[method-assign]
    screen._recover_text_focus = lambda _idx: SimpleNamespace(  # type: ignore[method-assign]
        set_text=lambda _t: (_ for _ in ()).throw(SessionCutoff("window_cutoff", "cutoff in set_text"))
    )
    with pytest.raises(SessionCutoff):
        screen._write_with_self_heal("hololive", [], index=0, clear_before_send_keys=False, label="search")


# ---------------------------------------------------------------------------
# M-C13-1 & H-C17-2 residual: base.py statusBarBackground, 5s focused_window,
# gms_help_overlay verification, clamped _keyguard_showing, spaces.py bouncer
# ---------------------------------------------------------------------------

def test_mc13_1_status_and_nav_bar_background_do_not_trigger_fake_usb_chooser() -> None:
    """Every Android app window has android:id/statusBarBackground & navigationBarBackground."""
    els = [
        Element(resource_id="android:id/statusBarBackground", bounds=(0, 0, 1080, 80)),
        Element(resource_id="android:id/navigationBarBackground", bounds=(0, 2380, 1080, 2460)),
        Element(resource_id="com.zhiliaoapp.musically:id/title", text="@techcreator", bounds=(40, 1800, 400, 1860)),
        # A non-caption overlay/banner text inside own app mentioning "use usb for" should NOT match has_os_dialog_id
        Element(resource_id="com.zhiliaoapp.musically:id/banner_hint", text="use usb for audio mic", bounds=(40, 1600, 700, 1660)),
    ]
    assert WarmupSessionDriver._detect_focus_hijack("tiktok", els) is None


def test_mc13_1_focused_window_uses_short_timeout_and_gms_help_verifies_dismissal() -> None:
    # 1. focused_window passes timeout<=5.0 on AdbPhone
    seen_timeouts: list[float] = []

    class _AdbStub(AdbPhone):
        def __init__(self) -> None:
            pass

        def focused_window(self, timeout: float = 20) -> str:
            seen_timeouts.append(timeout)
            return "mCurrentFocus=Window{u11 com.google.android.youtube/.Main}"

    adb_phone = _AdbStub()
    spec = build_vtubers_spec("youtube", watch_time_s=600)
    clock = SimClock(start=100.0)
    scr = SimpleNamespace(size=lambda: (1080, 2460), elements=lambda: [], press_back=lambda: None)
    drv = WarmupSessionDriver(spec, adb_phone, scr, lambda _e: None, clock=clock.now, sleep=clock.sleep)
    drv.app_package = "com.google.android.youtube"
    assert drv._recover_focus_and_os_overlays([]) is False
    assert seen_timeouts and seen_timeouts[0] <= 5.0

    # 2. gms_help_overlay must return False if gh_ is STILL present after second press_back
    gh_els = [Element(resource_id="com.google.android.gms:id/gh_help_toolbar", text="Help", bounds=(0, 0, 1080, 180))]
    backs: list[bool] = []
    events: list[dict] = []
    scr_stuck = SimpleNamespace(
        size=lambda: (1080, 2460),
        elements=lambda: list(gh_els),
        press_back=lambda: backs.append(True),
    )
    drv2 = WarmupSessionDriver(spec, FakePhone(guard=fake_warmup_guard()), scr_stuck, events.append, clock=clock.now, sleep=clock.sleep)
    drv2.app_package = "com.google.android.youtube"
    assert drv2._recover_focus_and_os_overlays(gh_els) is False
    assert len(backs) == 2
    assert not any(ev.get("name") == "focus recovered" for ev in events)


def test_hc17_2_residual_spaces_wake_screen_stealth_fails_closed_on_bouncer() -> None:
    """wake_screen_stealth must raise NonRecoverableStop and NEVER swipe on a PIN/bouncer screen."""
    class _BouncerPhone:
        SUPPORTS_SHELL_BATCH = True

        def __init__(self) -> None:
            self.calls: list[str] = []

        def shell(self, command: str, timeout: float = 20) -> str:
            self.calls.append(command)
            out: list[str] = []
            for p in [x.strip() for x in command.split(";")]:
                if p.startswith("echo "):
                    out.append(p[5:].strip())
                elif "mCurrentFocus" in p:
                    out.append("mCurrentFocus=Window{u0 KeyguardBouncer}")
                elif "dumpsys window policy" in p:
                    out.append("isKeyguardShowing=true")
            return "\n".join(out)

    p = _BouncerPhone()
    with pytest.raises(NonRecoverableStop):
        spaces.wake_screen_stealth(p, user_id=11, sleep=lambda _s: None)
    assert not any("input swipe" in c for c in p.calls)
    assert not any("KEYCODE_MENU" in c for c in p.calls)


def test_hc17_2_residual_base_keyguard_showing_clamps_timeout_to_remaining_window(monkeypatch) -> None:
    seen_kg_timeouts: list[float] = []

    class _AdbStub(AdbPhone):
        def __init__(self) -> None:
            pass

    monkeypatch.setattr(spaces, "wake_screen_stealth", lambda *_a, **_k: None)
    monkeypatch.setattr(
        spaces,
        "_keyguard_showing",
        lambda _p, timeout=10.0: seen_kg_timeouts.append(timeout) or False,
    )
    clock = SimClock(start=100.0)
    spec = build_vtubers_spec("youtube", watch_time_s=600)
    drv = WarmupSessionDriver(spec, _AdbStub(), SimpleNamespace(size=lambda: (1080, 2460)), lambda _e: None, clock=clock.now, sleep=clock.sleep)
    drv.app_package = "com.google.android.youtube"
    drv._remaining_window_s = lambda: 3.0  # type: ignore[method-assign]
    drv._resume_app_after_vpn = lambda _d: True  # type: ignore[method-assign]
    locked_els = [Element(resource_id="com.android.systemui:id/keyguard_clock", bounds=(0, 0, 1080, 400))]
    drv._recover_focus_and_os_overlays(locked_els)
    assert seen_kg_timeouts and seen_kg_timeouts[0] <= 3.0


# ---------------------------------------------------------------------------
# M-C12-1 & cli.py:3050: IG multiline comment composer + CLI LockHeld exit code
# ---------------------------------------------------------------------------

def test_mc12_1_ig_comments_sheet_detects_multiline_edittext() -> None:
    els = [
        Element(
            resource_id="com.instagram.android:id/layout_comment_thread_edittext_multiline",
            text="Add a comment...",
            bounds=(40, 2200, 900, 2320),
        )
    ]
    assert bench._is_ig_comments_sheet(els) is True


def test_cli_main_maps_inner_lock_held_to_exit_locked(tmp_path: Path, monkeypatch) -> None:
    events: list[dict] = []
    monkeypatch.setattr(cli, "emit", events.append)
    monkeypatch.setattr(cli, "setup", lambda *_a, **_k: None)
    monkeypatch.setattr(cli.Settings, "load", staticmethod(lambda: Settings(data_dir=tmp_path)))

    def _boom(_args, _settings):
        raise LockHeld("another robotapp holds phone.lock")

    monkeypatch.setattr(cli, "cmd_status", _boom)
    rc = cli.main(["status", "j1"])
    assert rc == cli.EXIT_LOCKED
    assert any(ev.get("reason_code") == "lock_held" for ev in events)


# ---------------------------------------------------------------------------
# M-C17-1: YouTubeWarmup._back_to_channel passes raw elements to check_environment
# ---------------------------------------------------------------------------

def test_mc17_1_youtube_back_to_channel_runs_check_environment_with_raw_elements() -> None:
    raw_seen: list[list[Element]] = []
    sys_el = Element(resource_id="com.android.systemui:id/statusBar", bounds=(0, 0, 1080, 80))
    tab_el = Element(text="Shorts", desc="Shorts", bounds=(200, 600, 400, 680), clickable=True)
    scr = SimpleNamespace(
        size=lambda: (1080, 2460),
        elements=lambda: [sys_el, tab_el],
        press_back=lambda: None,
    )
    clock = SimClock(start=100.0)
    spec = build_vtubers_spec("youtube", watch_time_s=600)
    drv = WarmupSessionDriver(spec, FakePhone(guard=fake_warmup_guard()), scr, lambda _e: None, clock=clock.now, sleep=clock.sleep)
    drv.check_environment = lambda els=None: raw_seen.append(list(els or []))  # type: ignore[method-assign]
    yt = object.__new__(YouTubeWarmup)
    yt.driver = drv
    yt.screen = scr
    yt.spec = spec
    yt._back_to_channel("hololiveenglish")
    assert raw_seen and any(e.resource_id == "com.android.systemui:id/statusBar" for e in raw_seen[0])

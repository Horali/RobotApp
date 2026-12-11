"""Tests for D15: TikTok posts route all touches through Input Neon's InputDriver."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from xml.sax.saxutils import escape

import pytest

from robotapp import media
from robotapp.engage import engage
from robotapp.fake import FakePhone
from robotapp.journal import Journal
from robotapp.post.base import POSTED, PostSpec
from robotapp.post.tiktok import TIKTOK_US, TikTokPoster
from robotapp.ui import Element, U2Screen
from robotapp.window import WindowGuard


def _xml_for(elements: list[Element]) -> str:
    nodes = []
    for e in elements:
        x1, y1, x2, y2 = e.bounds
        nodes.append(
            f'<node text="{escape(e.text)}" content-desc="{escape(e.desc)}" '
            f'resource-id="{escape(e.resource_id)}" bounds="[{x1},{y1}][{x2},{y2}]" '
            f'enabled="{"true" if e.enabled else "false"}" '
            f'clickable="{"true" if e.clickable else "false"}" '
            f'selected="{"true" if e.selected else "false"}" '
            f'checked="{"true" if e.checked else "false"}"/>'
        )
    return "<hierarchy>" + "".join(nodes) + "</hierarchy>"


class _FakeField:
    def __init__(self, device: "_StateMachineU2Device") -> None:
        self.device = device
        self.exists = True
        self.selector = {"className": "android.widget.EditText"}

    @property
    def info(self) -> dict[str, object]:
        return {"text": self.device.typed_texts[-1] if self.device.typed_texts else ""}

    def must_wait(self, timeout: float = 3.0) -> None:
        return None

    def set_text(self, value: str) -> None:
        self.device.typed_texts.append(value)

    def clear_text(self) -> None:
        return None


class _StateMachineU2Device:
    """Minimal uiautomator2 stub whose click/swipe FAIL if ever called, driven by InputDriver taps."""

    def __init__(self, states: dict[str, list[Element]], *, clipboard_text: str = "") -> None:
        self.states = states
        self.state = "home"
        self.posted = False
        # Empty until "Copy link" is tapped, like a real phone: the poster reads it BEFORE the tap too and
        # must not record a link that was already there (risk 3, 2026-12-12 review).
        self._copied_text = clipboard_text
        self.clipboard = ""
        self.typed_texts: list[str] = []
        self.stopped = 0
        self.started = 0
        self.u2_clicks = 0
        self.u2_swipes = 0
        self.jsonrpc = SimpleNamespace(
            click=self._forbid_click,
            swipePoints=self._forbid_swipe,
            setText=lambda _sel, txt: self.typed_texts.append(txt),
            clearTextField=lambda _sel: None,
        )

    def _forbid_click(self, *args, **kwargs):
        self.u2_clicks += 1
        raise AssertionError(f"u2 click must not be used when InputDriver is on: {args}")

    def _forbid_swipe(self, *args, **kwargs):
        self.u2_swipes += 1
        raise AssertionError(f"u2 swipe must not be used when InputDriver is on: {args}")

    def on_driver_tap(self, x: float, y: float) -> None:
        # Transition state based on the actual coordinates delivered to InputDriver!
        if self.state == "home":
            if x >= 800 and y >= 2200:
                self.state = "profile_after_post" if self.posted else "profile"
            elif 440 <= x <= 640 and y >= 2200:
                self.state = "camera"
        elif self.state == "profile":
            if 440 <= x <= 640 and y >= 2200:
                self.state = "camera"
            elif x <= 220 and y >= 2200:
                self.state = "home"
        elif self.state == "camera":
            # Bottom-left fallback coordinate (~118, 2148) opens gallery
            if x <= 300 and y >= 1900:
                self.state = "gallery"
        elif self.state == "gallery":
            # Videos tab keeps gallery; grid corner fallback (~183, 816) advances to editor
            if y >= 500:
                self.state = "editor"
        elif self.state == "editor":
            if x >= 800 and y >= 2150:
                self.state = "post_screen"
        elif self.state == "post_screen":
            if x >= 560 and y >= 2150:
                self.posted = True
                self.state = "home"
        elif self.state == "profile_after_post":
            # Last-resort grid coordinate (~183, 1080) opens video page
            if x <= 400 and 800 <= y <= 1300:
                self.state = "video_page"
        elif self.state == "video_page":
            if x >= 900 and 1700 <= y <= 1920:
                self.state = "share_sheet"
        elif self.state == "share_sheet":
            if x <= 350 and 1900 <= y <= 2200:
                self.clipboard = self._copied_text
                self.state = "video_page"

    def window_size(self) -> tuple[int, int]:
        return (1080, 2400)

    def dump_hierarchy(self) -> str:
        els = list(self.states[self.state])
        if self.state == "post_screen" and self.typed_texts:
            els.append(Element(text=self.typed_texts[-1], bounds=(40, 280, 700, 480), clickable=True))
        return _xml_for(els)

    def stop_uiautomator(self, wait: bool = True) -> None:
        self.stopped += 1

    def start_uiautomator(self) -> None:
        self.started += 1

    def click(self, *args, **kwargs) -> None:
        self._forbid_click(*args, **kwargs)

    def swipe(self, *args, **kwargs) -> None:
        self._forbid_swipe(*args, **kwargs)

    def press(self, key: str) -> None:
        if key == "back" and self.state in ("profile", "profile_after_post", "video_page", "share_sheet"):
            self.state = "home"

    def hide_keyboard(self) -> None:
        return None

    def screenshot(self, path: str) -> None:
        Path(path).write_bytes(b"\x89PNG\r\n\x1a\n")

    def __call__(self, **kwargs):
        return _FakeField(self)


class SpyInputDriver:
    """Drop-in spy implementing Input Neon's InputDriver surface."""

    def __init__(self, events: list[str], on_tap=None) -> None:
        self.events = events
        self._on_tap = on_tap
        self.started = 0
        self.closed = 0
        self.taps: list[tuple[float, float]] = []
        self.long_presses: list[tuple[float, float]] = []
        self.swipes: list[tuple[tuple[float, float], tuple[float, float]]] = []
        self.feed_swipes: list[tuple[int, int]] = []

    def start(self) -> str:
        self.started += 1
        self.events.append("input_driver.start")
        return "uhid"

    def close(self) -> None:
        self.closed += 1
        self.events.append("input_driver.close")

    def tap(self, x: float, y: float, *, width=None, height=None, duration_ms=None) -> None:
        self.taps.append((float(x), float(y)))
        self.events.append(f"input_driver.tap:{int(x)},{int(y)}")
        if callable(self._on_tap):
            self._on_tap(x, y)

    def long_press(self, x: float, y: float, *, width=None, height=None, duration_ms=650.0) -> None:
        self.long_presses.append((float(x), float(y)))

    def swipe(self, start, end, *, width=None, height=None, duration_s=None, kind="swipe") -> None:
        self.swipes.append((start, end))

    def feed_swipe(self, width=None, height=None, *, direction="up") -> None:
        self.feed_swipes.append((int(width or 0), int(height or 0)))
        self.events.append("input_driver.feed_swipe")


class _SpyPhone(FakePhone):
    def __init__(self, events: list[str], *, guard: WindowGuard) -> None:
        super().__init__(guard=guard)
        self.events = events
        self.raw_taps: list[tuple[int, int]] = []
        self.raw_swipes: list[tuple[int, int, int, int, int]] = []

    def start_app(self, package: str, user_id: int) -> None:
        self.events.append(f"phone.start_app:{package}")
        super().start_app(package, user_id)

    def tap(self, x: int, y: int) -> None:
        self.raw_taps.append((x, y))
        super().tap(x, y)

    def swipe(self, x1: int, y1: int, x2: int, y2: int, ms: int = 300) -> None:
        self.raw_swipes.append((x1, y1, x2, y2, ms))
        super().swipe(x1, y1, x2, y2, ms)

    def fore_app(self) -> tuple[str | None, str | None]:
        return (TIKTOK_US, ".MainActivity")


def _no_sleep(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("robotapp.post.tiktok.time.sleep", lambda _s: None)
    monkeypatch.setattr("robotapp.ui.time.sleep", lambda _s: None)
    monkeypatch.setattr("robotapp.ui.jitter", lambda *_a, **_kw: None)
    monkeypatch.setattr("robotapp.recovery.time.sleep", lambda _s: None)
    monkeypatch.setattr("robotapp.engage.time.sleep", lambda _s: None)


def _open_guard() -> WindowGuard:
    return WindowGuard(allow_outside=True)


def test_tiktok_post_starts_driver_before_launch_and_routes_every_touch_via_driver(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _no_sleep(monkeypatch)
    events: list[str] = []
    guard = _open_guard()
    phone = _SpyPhone(events, guard=guard)

    states = {
        "home": [
            Element(text="For You", bounds=(200, 100, 420, 160)),
            Element(text="Following", bounds=(450, 100, 680, 160)),
            Element(text="Home", bounds=(40, 2240, 200, 2360), clickable=True),
            Element(desc="Create", bounds=(470, 2240, 610, 2360), clickable=True),
            Element(text="Profile", bounds=(860, 2240, 1050, 2360), clickable=True),
        ],
        "profile": [
            Element(text="@speedclips", bounds=(300, 320, 780, 390)),
            Element(text="Followers", bounds=(360, 460, 560, 520)),
            Element(text="Following", bounds=(120, 460, 320, 520)),
            Element(text="Home", bounds=(40, 2240, 200, 2360), clickable=True),
            Element(desc="Create", bounds=(470, 2240, 610, 2360), clickable=True),
        ],
        # Camera with NO "Upload" label and NO corner tile -> tests coordinate fallback!
        "camera": [
            Element(text="Add sound", bounds=(380, 100, 700, 170)),
            Element(text="Flip", bounds=(920, 240, 1040, 340)),
        ],
        # Gallery with no clickable tile -> tests grid-corner coordinate fallback!
        "gallery": [
            Element(text="Videos", bounds=(40, 180, 240, 260), clickable=True),
            Element(text="Photos", bounds=(280, 180, 480, 260), clickable=True),
            Element(text="0:22", bounds=(180, 700, 280, 750)),
        ],
        "editor": [
            Element(text="Add sound", bounds=(350, 100, 700, 170)),
            Element(text="Next", bounds=(820, 2200, 1040, 2320), clickable=True),
        ],
        "post_screen": [
            Element(text="Add description", bounds=(40, 280, 700, 480), clickable=True),
            Element(text="Everyone can view", bounds=(40, 960, 600, 1040)),
            Element(text="Post", bounds=(560, 2200, 1040, 2320), clickable=True),
        ],
        # Profile with no clickable tile -> tests _open_newest_video coordinate fallback!
        "profile_after_post": [
            Element(text="@speedclips", bounds=(300, 320, 780, 390)),
            Element(text="Followers", bounds=(360, 460, 560, 520)),
            Element(text="Following", bounds=(120, 460, 320, 520)),
            Element(text="0", bounds=(40, 1000, 320, 1080)),
        ],
        "video_page": [
            Element(desc="Share", bounds=(920, 1760, 1040, 1880), clickable=True),
        ],
        "share_sheet": [
            Element(text="Copy link", bounds=(100, 1960, 300, 2140), clickable=True),
        ],
    }

    device = _StateMachineU2Device(
        states, clipboard_text="https://www.tiktok.com/@speedclips/video/744555111222333"
    )
    driver = SpyInputDriver(events, on_tap=device.on_driver_tap)
    screen = U2Screen(device, guard, serial="real-serial", input_driver=driver)
    journal = Journal(tmp_path / "robot.db")
    journal.start_job("job-tt", "sitting", brand="speed")

    video = tmp_path / "clip.mp4"
    video.write_bytes(b"\x00" * 1024)
    spec = PostSpec(
        upload_id="u-d15",
        platform="tiktok",
        video=video,
        length_s=22.0,
        caption="testing driver",
        hashtags=["#gaming"],
        expect_handle="@speedclips",
    )

    t = [0.0]

    def fake_monotonic() -> float:
        t[0] += 0.5
        return t[0]

    monkeypatch.setattr("robotapp.engage.time.monotonic", fake_monotonic)
    monkeypatch.setattr("robotapp.engage.in_window", lambda _now=None: True)
    monkeypatch.setattr("robotapp.engage.build_mode", lambda: True)
    monkeypatch.setattr(
        "robotapp.post.tiktok.engage",
        lambda ph, screen=None, **kw: engage(ph, minutes=(0.05, 0.05), screen=screen),
    )

    poster = TikTokPoster(
        phone, screen, journal, "job-tt", package=TIKTOK_US, user=10, incidents_dir=tmp_path / "inc"
    )
    result = poster.post(spec, dry_run=False)

    assert result.outcome == POSTED
    assert result.url == "https://www.tiktok.com/@speedclips/video/744555111222333"
    # 1. InputDriver started BEFORE TikTok am start (no /dev/uinput hot-plug after launch)
    assert driver.started >= 1
    assert events.index("input_driver.start") < events.index(f"phone.start_app:{TIKTOK_US}")
    # 2. Every tap (including gallery/grid/profile coordinate fallbacks) used InputDriver
    assert len(driver.taps) >= 8
    assert phone.raw_taps == []
    assert device.u2_clicks == 0
    # 3. Engage detached u2 and used InputDriver.feed_swipe with zero raw adb swipes
    assert len(driver.feed_swipes) >= 1
    assert phone.raw_swipes == []
    assert device.u2_swipes == 0


def test_tiktok_coordinate_fallbacks_route_through_screen_tap_xy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _no_sleep(monkeypatch)
    events: list[str] = []
    guard = _open_guard()
    phone = _SpyPhone(events, guard=guard)
    driver = SpyInputDriver(events)
    device = _StateMachineU2Device({"home": []})
    screen = U2Screen(device, guard, serial="real-serial", input_driver=driver)
    journal = Journal(tmp_path / "robot.db")

    poster = TikTokPoster(phone, screen, journal, "job-fb", package=TIKTOK_US, user=10)
    poster._open_gallery(force_point=True)
    poster._open_gallery(force_point=False)

    assert len(driver.taps) == 2
    assert phone.raw_taps == []
    assert device.u2_clicks == 0


def test_media_uses_dcim_camera_and_vid_prefix() -> None:
    assert media.ROBOT_FOLDER == "DCIM/Camera"
    phone = FakePhone(guard=_open_guard())
    src = Path(__file__)
    remote = media.push_video(phone, src, user_id=0)
    assert remote.startswith("/storage/emulated/0/DCIM/Camera/VID_")
    assert remote.endswith(".mp4")


def test_sitting_reattach_reuses_live_input_driver_and_closes_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import argparse
    import json
    from robotapp import cli
    from robotapp.config import Settings

    events: list[str] = []
    driver = SpyInputDriver(events)
    attached_drivers: list[object] = []

    class _FakeScreenWithDriver:
        def __init__(self, drv):
            self.input_driver = drv
            self.detached = 0
            self.closed = 0

        def detach(self) -> None:
            self.detached += 1

        def close(self) -> None:
            self.closed += 1
            if self.input_driver is not None:
                self.input_driver.close()

    def fake_screen_for(phone, settings, *, input_driver=None):
        drv = input_driver if input_driver is not None else driver
        attached_drivers.append(drv)
        return _FakeScreenWithDriver(drv)

    def fake_run_sitting(sitting, phone, screen, journal, chameleon, emit, **kw):
        reattached = kw["reconnect_screen"]()
        assert reattached.input_driver is driver
        return []

    sitting_file = tmp_path / "sitting.json"
    sitting_file.write_text(
        json.dumps({"proto": 1, "job_id": "j-drv", "brand": "speed", "user": 10, "posts": []}),
        encoding="utf-8",
    )
    settings = Settings(
        adb=Path("adb"),
        serial="fake",
        chameleon_url="http://127.0.0.1:1",
        chameleon_token="",
        data_dir=tmp_path,
    )
    phone = FakePhone(guard=_open_guard())
    monkeypatch.setattr(cli, "build", lambda args, s: (phone, "fake"))
    monkeypatch.setattr(cli, "screen_for", fake_screen_for)
    monkeypatch.setattr(cli, "enter_space", lambda ph, u: None)
    monkeypatch.setattr(cli, "leave_space", lambda ph: None)
    monkeypatch.setattr(cli, "ensure_vpn", lambda *a, **kw: True)
    monkeypatch.setattr("robotapp.sitting.run", fake_run_sitting)

    args = argparse.Namespace(file=str(sitting_file), dry_run=True, fake=True, json=True)
    rc = cli.cmd_sitting(args, settings)
    assert rc == cli.EXIT_OK
    assert attached_drivers == [driver, driver]
    assert driver.closed == 1


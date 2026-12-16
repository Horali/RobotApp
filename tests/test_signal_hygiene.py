"""Tests verifying OS, space, timezone, media, IME, accessibility, and warmup signal hygiene."""

from __future__ import annotations

import argparse
import json
import random
import re
from datetime import datetime, timedelta, timezone as dt_tz
from types import SimpleNamespace

import pytest

from robotapp import cli, engage as engage_mod, media as media_mod, timezone as tz_mod
from robotapp.fake import FakePhone, FakeScreen, fake_guard, fake_warmup_guard
from robotapp.spaces import (
    ADB_KEYBOARD_IME,
    META_COMPANION_PACKAGES,
    SPACE_BLOATWARE,
    Spaces,
    restore_stock_ime,
    silence_bloatware,
)
from robotapp.warmup import WarmupSessionDriver, WarmupSpec


def test_spaces_never_disable_meta_companions_and_set_human_display_ime_locale() -> None:
    for pkg in META_COMPANION_PACKAGES:
        assert pkg not in SPACE_BLOATWARE

    phone = FakePhone(guard=fake_guard())
    phone.expect(
        r"ime list -a -s --user 11",
        "com.facemoji.lite.transsion/com.baidu.simeji.SimejiIME\ncom.github.uiautomator/.AdbKeyboard\n",
    )
    silence_bloatware(phone, 11)
    joined = "\n".join(phone.commands)

    assert "pm enable --user 11 com.facebook.services" in joined
    assert "pm enable --user 11 com.facebook.appmanager" in joined
    assert "pm disable-user --user 11 com.facebook.services" not in joined
    assert "pm disable-user --user 11 com.facebook.appmanager" not in joined
    assert "screen_brightness_mode 1" in joined
    assert "screen_brightness 1 " not in joined
    m = re.search(r"screen_brightness (\d+)", joined)
    assert m is not None and 68 <= int(m.group(1)) <= 148
    assert "screen_off_timeout 1800000" not in joined
    assert "system_locales en-US" in joined
    assert "accessibility_enabled 0" in joined
    assert f"ime disable --user 11 {ADB_KEYBOARD_IME}" in joined
    assert "ime set --user 11 com.facemoji.lite.transsion/com.baidu.simeji.SimejiIME" in joined


def test_spaces_grant_media_does_not_contradict_post_notifications() -> None:
    phone = FakePhone(guard=fake_guard())
    Spaces(phone).grant_media(11)
    joined = "\n".join(phone.commands)
    assert "POST_NOTIFICATION ignore" not in joined
    assert "RUN_ANY_IN_BACKGROUND allow" in joined


def test_restore_stock_ime_skips_adb_keyboard() -> None:
    phone = FakePhone(guard=fake_guard())
    phone.expect(
        r"ime list -a -s --user 10",
        "com.github.uiautomator/.AdbKeyboard\ncom.google.android.inputmethod.latin/com.android.inputmethod.latin.LatinIME\n",
    )
    chosen = restore_stock_ime(phone, 10)
    assert chosen == "com.google.android.inputmethod.latin/com.android.inputmethod.latin.LatinIME"
    joined = "\n".join(phone.commands)
    assert f"ime disable --user 10 {ADB_KEYBOARD_IME}" in joined


def test_timezone_syncs_oem_global_keys_and_accepts_custom_us_zone() -> None:
    phone = FakePhone(guard=fake_guard())
    assert tz_mod.to_us(phone, "America/Chicago") == "America/Chicago"
    assert "settings put global family_timezone America/Chicago" in phone.commands
    assert "settings put global roam_timezone America/Chicago" in phone.commands

    assert tz_mod.to_jakarta(phone) == "Asia/Jakarta"
    assert "settings put global family_timezone Asia/Jakarta" in phone.commands
    assert "settings put global roam_timezone Asia/Jakarta" in phone.commands


def test_media_staging_uses_natural_android_names_and_manifest_pruning(tmp_path, monkeypatch) -> None:
    manifest = tmp_path / "staged.json"
    monkeypatch.setattr(media_mod, "STAGED_MANIFEST", manifest)
    clip = tmp_path / "clip.mp4"
    clip.write_bytes(b"video bytes")
    img = tmp_path / "pfp.png"
    img.write_bytes(b"png bytes")

    phone0 = FakePhone(guard=fake_guard())
    v0 = media_mod.push_video(phone0, clip, 0)
    i0 = media_mod.push_image(phone0, img, 0)
    assert "/DCIM/Camera/VID_" in v0 and "robot" not in v0.lower()
    assert "/Pictures/IMG_" in i0 and "robot" not in i0.lower()

    fname = v0.rsplit("/", 1)[-1]
    media_mod.prune_robot_videos(phone0, 0)
    joined = "\n".join(phone0.commands)
    assert f"rm -f /storage/emulated/0/DCIM/Camera/{fname}" in joined
    assert f"_display_name='{fname}'" in joined
    assert "_display_name LIKE 'robot-%.mp4'" in joined


def test_cmd_warmup_sets_us_timezone_and_restores_jakarta(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("ROBOTAPP_BUILD_MODE", "1")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    monkeypatch.setattr("robotapp.config.Settings.load", classmethod(lambda cls: cls(data_dir=tmp_path / "data")))

    seen_zones: list[str] = []
    phone = FakePhone(guard=fake_warmup_guard())
    orig_set_tz = phone.set_timezone

    def spy_tz(zone: str) -> str:
        seen_zones.append(zone)
        return orig_set_tz(zone)

    phone.set_timezone = spy_tz
    monkeypatch.setattr(cli, "build", lambda args, settings, mode="post": (phone, None))
    monkeypatch.setattr(cli, "enter_space", lambda p, u: None)
    monkeypatch.setattr(cli, "leave_space", lambda p: None)

    spec_path = tmp_path / "w.json"
    spec_path.write_text(
        json.dumps(
            {
                "proto": 1,
                "job_id": "tz-w1",
                "brand": "vtubers Clips",
                "brand_id": "a3fbbea9b9fb493bb1473577aa94ad95",
                "user": 11,
                "profile_id": "p1",
                "platform": "instagram",
                "account_handle": "horalixscripts8",
                "day_index": 1,
                "targets": {"watch_time_s": 8, "likes": 0},
                "search_queries": ["vtuber"],
                "test_mode": True,
            }
        ),
        encoding="utf-8",
    )
    rc = cli.main(["--fake", "warmup", "--file", str(spec_path), "--test-mode"])
    assert rc == 0
    assert seen_zones[0] == "America/New_York"
    assert seen_zones[-1] == "Asia/Jakarta"
    assert phone.timezone() == "Asia/Jakarta"


def test_signup_dob_is_randomized_when_omitted_and_honored_when_explicit() -> None:
    explicit = argparse.Namespace(birth_year=1999, birth_month=8, birth_day=21)
    assert cli._resolve_signup_dob(explicit) == (1999, 8, 21)

    omitted = argparse.Namespace(birth_year=None, birth_month=None, birth_day=None)
    rng = random.Random(12345)
    dobs = {cli._resolve_signup_dob(omitted, rng=rng) for _ in range(15)}
    assert len(dobs) >= 10
    for y, m, d in dobs:
        assert 1995 <= y <= 2004
        assert 1 <= m <= 12
        assert 1 <= d <= 28


def test_warmup_driver_pause_jitters_and_watch_detaches_screen() -> None:
    spec = WarmupSpec.from_json(
        {
            "proto": 1,
            "job_id": "j-pause",
            "brand": "b",
            "brand_id": "a3fbbea9b9fb493bb1473577aa94ad95",
            "user": 11,
            "profile_id": "p1",
            "platform": "instagram",
            "day_index": 1,
            "targets": {"watch_time_s": 10},
        }
    )
    assert spec.time_zone == "America/New_York"

    class DetachScreen(FakeScreen):
        def __init__(self) -> None:
            super().__init__()
            self.detached = 0

        def detach(self) -> None:
            self.detached += 1

    sleeps: list[float] = []
    scr = DetachScreen()
    driver = WarmupSessionDriver(
        spec, FakePhone(guard=fake_warmup_guard()), scr, lambda _e: None, sleep=sleeps.append, rng=random.Random(7)
    )
    vals = [driver.pause(1.5) for _ in range(8)]
    assert len({round(v, 4) for v in vals}) >= 6
    driver.watch_slice_loop(6.0)
    assert scr.detached >= 1


def test_engage_detaches_screen_and_uses_input_driver(monkeypatch) -> None:
    wib = dt_tz(timedelta(hours=7))
    now = [0.0]
    clock = SimpleNamespace(monotonic=lambda: now[0], sleep=lambda s: now.__setitem__(0, now[0] + max(0.0, float(s))))
    fixed_dt = SimpleNamespace(now=lambda tz=None: datetime(2026, 12, 7, 7, 0, tzinfo=wib))
    monkeypatch.setattr(engage_mod, "time", clock)
    monkeypatch.setattr(engage_mod, "datetime", fixed_dt)

    class FakeDriver:
        def __init__(self) -> None:
            self.swipes = 0

        def feed_swipe(self, width: int, height: int) -> None:
            self.swipes += 1

    class DetachableScreen:
        def __init__(self, drv) -> None:
            self.input_driver = drv
            self.detached = 0
            self.curve_calls = 0

        def detach(self) -> None:
            self.detached += 1

        def swipe_curve(self, plan) -> None:
            self.curve_calls += 1

    drv = FakeDriver()
    scr = DetachableScreen(drv)
    phone = FakePhone(guard=fake_guard())
    spent = engage_mod.engage(phone, minutes=(0.25, 0.25), screen=scr)
    assert spent >= 15.0
    assert scr.detached == 1
    assert drv.swipes >= 1
    assert scr.curve_calls == 0
    assert not any(c.startswith("input swipe") for c in phone.commands)


def test_u2screen_detach_reattach_input_driver_and_ime_restore(monkeypatch) -> None:
    from robotapp import ui
    from robotapp.ui import Element, U2Screen

    monkeypatch.setattr(ui, "time", SimpleNamespace(monotonic=lambda: 0.0, sleep=lambda s: None))

    events: list[str] = []

    class FakeDevice:
        def stop_uiautomator(self, wait=True) -> None:
            events.append(f"stop:{wait}")

        def start_uiautomator(self) -> None:
            events.append("start")

        def window_size(self):
            events.append("window_size")
            return 1080, 2460

        def dump_hierarchy(self) -> str:
            events.append("dump")
            return "<hierarchy><node text='Home' bounds='[0,0][100,100]' clickable='true' enabled='true'/></hierarchy>"

        def set_input_ime(self, enable: bool) -> None:
            events.append(f"ime:{enable}")

        def send_keys(self, text: str) -> None:
            events.append(f"send_keys:{text}")

        def __call__(self, **kwargs):
            class BrokenField:
                exists = False

                def set_text(self, _t):
                    raise RuntimeError("refused")

                def clear_text(self):
                    raise RuntimeError("refused")

            return BrokenField()

    class FakeInputDriver:
        def __init__(self) -> None:
            self.calls: list[tuple] = []

        def tap(self, x: int, y: int, *, width: int, height: int) -> None:
            self.calls.append(("tap", x, y, width, height))

        def feed_swipe(self, *, width: int, height: int) -> None:
            self.calls.append(("feed_swipe", width, height))

        def close(self) -> None:
            self.calls.append(("close",))

    drv = FakeInputDriver()
    scr = U2Screen(FakeDevice(), guard=fake_guard(), serial="fake:5555", input_driver=drv)
    assert scr.size() == (1080, 2460)

    # Detach stops UiAutomation; tap and swipe_up use InputDriver without reattaching u2!
    scr.detach()
    assert "stop:True" in events
    scr.tap(Element(text="Like", bounds=(800, 1200, 950, 1350), clickable=True))
    scr.swipe_up()
    assert "start" not in events
    assert [c[0] for c in drv.calls] == ["tap", "feed_swipe"]

    # Reading elements lazily reattaches u2
    els = scr.elements()
    assert "start" in events and "dump" in events
    assert any(e.text == "Home" for e in els)

    # Fallback send_keys immediately restores stock IME (set_input_ime(False))
    scr.type_text("hello")
    assert "send_keys:hello" in events
    assert "ime:False" in events

    # Close detaches u2 and destroys UHID InputDriver
    scr.close()
    assert drv.calls[-1] == ("close",)


"""Offline red-then-green integration tests for [NSF2] live entry, feed-only, and YouTube guard paths."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from robotapp import adb as adb_mod
from robotapp import reconnect as rec_mod
from robotapp.errors import NeedsHuman, NonRecoverableStop
from robotapp.ui import Element
from robotapp.warmup import nichebench as bench
from robotapp.warmup.base import SessionCutoff
from robotapp.warmup.playback_proof import stable_watch_id
from robotapp.warmup.probe_device import PINNED_MODEL, PINNED_USB_SERIAL, PinnedUsbAdbPhone
from robotapp.warmup.replay_screen import SimClock, build_vtubers_spec
from robotapp.warmup.search_budget import record_live_search
from robotapp.warmup.youtube import YouTubeWarmup

MIXED_USB_INVENTORY = (
    "List of devices attached\n"
    "R5CY123456 device product:pa2qxxx model:SM_S936B device:pa2q transport_id:1\n"
    f"192.168.1.52:5555 device product:X6815D-GL model:{PINNED_MODEL} device:Infinix-X6815D transport_id:2\n"
    f"{PINNED_USB_SERIAL} device product:X6815D-GL model:{PINNED_MODEL} device:Infinix-X6815D transport_id:4\n"
)


def _write_status(data_dir: Path, state: str = "idle", job: str = "sitting") -> Path:
    data_dir.mkdir(parents=True, exist_ok=True)
    path = data_dir / "status.json"
    path.write_text(
        json.dumps({"updated_at": "2026-12-15T14:00:00+07:00", "job": job, "state": state}),
        encoding="utf-8",
    )
    return path


def _make_live_env(
    monkeypatch,
    tmp_path: Path,
    *,
    app: str,
    inventory: str = MIXED_USB_INVENTORY,
    initial_user: int = 0,
    battery_temp: float = 36.0,
    worker_cls=None,
    raw_screen=None,
    trace: list | None = None,
):
    shared = tmp_path / "main_data"
    wt = tmp_path / "wt_data"
    shared.mkdir(parents=True, exist_ok=True)
    wt.mkdir(parents=True, exist_ok=True)
    _write_status(shared, "idle")
    events = trace if trace is not None else []
    active_user = [initial_user]
    adb_cmds: list[list[str]] = []

    def fake_subprocess_run(cmd, **_kw):
        cmd_list = [str(c) for c in cmd]
        adb_cmds.append(cmd_list)
        if cmd_list[1:] == ["devices", "-l"]:
            return SimpleNamespace(returncode=0, stdout=inventory, stderr="")
        assert cmd_list[1:3] == ["-s", PINNED_USB_SERIAL], f"contacted wrong device: {cmd_list}"
        shell_cmd = " ".join(cmd_list[4:]) if len(cmd_list) >= 5 and cmd_list[3] == "shell" else ""
        def _ok(txt: str):
            return SimpleNamespace(returncode=0, stdout=txt if _kw.get("text") else txt.encode(), stderr="" if _kw.get("text") else b"")
        if shell_cmd == "getprop ro.serialno":
            return _ok(f"{PINNED_USB_SERIAL}\n")
        if shell_cmd == "getprop ro.product.model":
            return _ok(f"{PINNED_MODEL}\n")
        if shell_cmd == "am get-current-user":
            return _ok(f"{active_user[0]}\n")
        if shell_cmd == "cmd user list":
            u11_run = "" if active_user[0] == 0 and ("stop", 11) in events else " running"
            return _ok(f"Users:\n\tUserInfo{{0:Owner:4c13}} running\n\tUserInfo{{11:US 1:410}}{u11_run}\n")
        if shell_cmd.startswith("am switch-user "):
            u = int(shell_cmd.split()[-1])
            events.append(("switch", u))
            active_user[0] = u
            return SimpleNamespace(returncode=0, stdout=b"", stderr=b"")
        if shell_cmd.startswith("am stop-user "):
            u = int(shell_cmd.split()[-1])
            events.append(("stop", u))
            return SimpleNamespace(returncode=0, stdout=b"", stderr=b"")
        if "get system screen_off_timeout" in shell_cmd:
            return SimpleNamespace(returncode=0, stdout=b"30000\n", stderr=b"")
        if shell_cmd == "dumpsys battery":
            temp_tenths = int(round(battery_temp * 10))
            return SimpleNamespace(
                returncode=0,
                stdout=f"  level: 88\n  temperature: {temp_tenths}\n  status: 2\n".encode(),
                stderr=b"",
            )
        if "__RB_BSEP_" not in shell_cmd and "/proc/meminfo" in shell_cmd:
            return SimpleNamespace(
                returncode=0,
                stdout=(
                    b"MemTotal: 7938048 kB\nMemFree: 612352 kB\nMemAvailable: 3891200 kB\n"
                    b"SwapTotal: 3145724 kB\nSwapFree: 2621440 kB\n"
                ),
                stderr=b"",
            )
        if "__RB_BSEP_" not in shell_cmd and "/proc/loadavg" in shell_cmd:
            return SimpleNamespace(returncode=0, stdout=b"1.85 1.42 1.18 2/1120 14820\n", stderr=b"")
        return SimpleNamespace(returncode=0, stdout=b"", stderr=b"")

    monkeypatch.setattr(adb_mod.subprocess, "run", fake_subprocess_run)
    monkeypatch.setattr(
        rec_mod,
        "load_transport_cache",
        lambda *_a, **_kw: (_ for _ in ()).throw(AssertionError("build probe must not read transport cache")),
    )
    monkeypatch.setattr(
        rec_mod,
        "save_transport_cache",
        lambda *_a, **_kw: (_ for _ in ()).throw(AssertionError("build probe must not write transport cache")),
    )
    monkeypatch.setattr(
        bench,
        "discover_serial",
        lambda *_a, **_kw: (_ for _ in ()).throw(AssertionError("build probe must use open_pinned_usb_phone")),
    )
    monkeypatch.setattr(bench, "SHARED_DATA", shared)
    monkeypatch.setattr(bench, "WORKTREE_DATA", wt)
    monkeypatch.setattr(
        bench,
        "PhoneLock",
        lambda **_kw: SimpleNamespace(
            acquire=lambda **_kw: events.append("lock"),
            release=lambda: (events.append("release") or True),
        ),
    )
    monkeypatch.setattr(bench, "wake_screen_stealth", lambda _p, u, **_kw: events.append(("wake", u)))
    monkeypatch.setattr(bench, "restore_screen_timeout", lambda _p, u, v: events.append(("timeout", u, v)))
    monkeypatch.setattr(bench, "ensure_standby_active", lambda *_a, **_kw: None)
    monkeypatch.setattr(bench, "ensure_vpn", lambda *_a, **_kw: True)
    monkeypatch.setattr(bench, "vpn_state", lambda *_a, **_kw: {"up": True, "sfa_alive": True})
    monkeypatch.setattr(bench, "vpn_ready", lambda _st: True)
    monkeypatch.setattr(bench.timezone, "set_zone", lambda _p, z: events.append(("zone", z)))

    default_screen = raw_screen or SimpleNamespace(
        elements=lambda *, force_ocr=False: [Element(text="App", bounds=(0, 0, 1080, 2400), clickable=True)],
        detach=lambda: events.append("detach"),
        size=lambda: (1080, 2400),
        tap_xy=lambda x, y, **_kw: events.append(("tap_xy", x, y)),
        press_back=lambda: events.append("back"),
        swipe_curve=lambda _p: events.append("swipe"),
        swipe_up=lambda: events.append("swipe_up"),
        type_text=lambda txt, **_kw: events.append(("type_text", txt)),
        set_text=lambda txt: events.append(("set_text", txt)),
        clear_field=lambda **_kw: events.append("clear_field"),
        human=SimpleNamespace(tap_point=lambda b: ((b[0] + b[2]) // 2, (b[1] + b[3]) // 2)),
    )
    monkeypatch.setattr(
        bench.U2Screen,
        "connect",
        lambda serial, **_kw: (events.append(("u2_connect", serial)), default_screen)[1],
    )
    if worker_cls is not None:
        monkeypatch.setitem(bench.RUNNERS, app, worker_cls)
    return shared, wt, events, adb_cmds


# -- 1. Pinned USB integration in run_live ---------------------------------------------------------


def test_build_probe_uses_open_pinned_usb_phone_ignores_unrelated_rows_and_restores_user0(tmp_path, monkeypatch):
    now_t = datetime(2026, 12, 15, 14, 0, tzinfo=bench.WIB)
    seen = {}

    class InspectWorker:
        package = "com.instagram.android"

        def __init__(self, driver):
            self.driver = driver
            self.spec = driver.spec
            self.phone = driver.phone
            self.screen = driver.screen
            self.poster = SimpleNamespace(
                _open=lambda: None,
                _back_to_feed=lambda: None,
                _handle=lambda: bench.HANDLES["instagram"],
            )

        def _run_seed_phase(self):
            seen["phone_cls"] = type(self.phone)
            seen["serial"] = self.phone.serial
            seen["wifi_sync"] = self.phone.sync_wifi_if_needed(force=True)
            seen["shots_dir"] = self.driver.shots_dir
            self.driver.shot("must_not_write")
            return False

    for initial_user in (0, 11):
        trace = []
        seen.clear()
        shared, wt, _, adb_cmds = _make_live_env(
            monkeypatch, tmp_path / f"u{initial_user}", app="instagram",
            initial_user=initial_user, worker_cls=InspectWorker, trace=trace,
        )
        out_dir = wt / "nichebench"
        bench.run_live(
            "instagram", minutes=8.0, sample_feed=0, label=f"u{initial_user}",
            out_dir=out_dir, allow_writes=False, vtubers_build_probe=True,
            now=lambda: now_t, sleep=lambda _s: None,
        )
        assert seen["phone_cls"] is PinnedUsbAdbPhone
        assert seen["serial"] == PINNED_USB_SERIAL
        assert seen["wifi_sync"]["action"] == "disabled_pinned_usb"
        assert seen["shots_dir"] is None
        assert ("u2_connect", PINNED_USB_SERIAL) in trace
        assert ("switch", 0) in trace
        assert ("stop", 11) in trace
        assert ("zone", bench.timezone.JAKARTA) in trace
        assert trace[-1] == "release"
        # No raw PNG screenshots written under out_dir and nothing written to main shared dir.
        assert list(out_dir.rglob("*.png")) == []
        assert not (shared / "transports.json").exists()
        assert not (wt / "transports.json").exists()
        assert all(cmd[1:3] == ["-s", PINNED_USB_SERIAL] for cmd in adb_cmds if "-s" in cmd)


def test_build_probe_rejects_out_dir_under_main_shared_data(tmp_path, monkeypatch):
    now_t = datetime(2026, 12, 15, 14, 0, tzinfo=bench.WIB)
    shared = tmp_path / "RobotApp" / "data"
    wt = tmp_path / "RobotApp-nsf2" / "data"
    shared.mkdir(parents=True)
    wt.mkdir(parents=True)
    monkeypatch.setattr(bench, "SHARED_DATA", shared)
    monkeypatch.setattr(bench, "WORKTREE_DATA", wt)
    with pytest.raises(ValueError, match="main RobotApp/data"):
        bench.run_live(
            "instagram", minutes=8.0, sample_feed=0, label="badout",
            out_dir=shared / "nichebench", allow_writes=False, vtubers_build_probe=True,
            now=lambda: now_t,
        )


def test_build_probe_rejects_wrong_initial_user_and_wifi_only_inventory(tmp_path, monkeypatch):
    now_t = datetime(2026, 12, 15, 14, 5, tzinfo=bench.WIB)

    # Foreign User 12 active -> fails closed before switching to User 11.
    trace12 = []
    _make_live_env(monkeypatch, tmp_path / "u12", app="tiktok", initial_user=12, trace=trace12)
    rep12 = bench.run_live(
        "tiktok", minutes=8.0, sample_feed=0, label="u12", out_dir=tmp_path / "out12",
        allow_writes=False, vtubers_build_probe=True, now=lambda: now_t, sleep=lambda _s: None,
    )
    assert rep12["cases"][0]["reason"] == "user_guard"
    assert ("switch", 11) not in trace12
    assert trace12 == ["lock", "release"]

    # Wi-Fi only inventory -> device_guard before contacting any device.
    trace_wifi = []
    wifi_only = f"List of devices attached\n192.168.1.52:5555 device model:{PINNED_MODEL}\n"
    _make_live_env(monkeypatch, tmp_path / "wifi", app="youtube", inventory=wifi_only, trace=trace_wifi)
    rep_wifi = bench.run_live(
        "youtube", minutes=8.0, sample_feed=0, label="wifi", out_dir=tmp_path / "outw",
        allow_writes=False, vtubers_build_probe=True, now=lambda: now_t, sleep=lambda _s: None,
    )
    assert rep_wifi["cases"][0]["reason"] == "device_guard"
    assert trace_wifi == ["lock", "release"]


# -- 2. Identity-first entry via verify_probe_account on TT, IG, YT (pass + fail/stop paths) ------


@pytest.mark.parametrize("app,mode", [
    ("instagram", "wrong_handle"),
    ("instagram", "captcha"),
    ("tiktok", "wrong_handle"),
    ("tiktok", "captcha"),
    ("youtube", "wrong_handle"),
    ("youtube", "logged_out"),
])
def test_real_entry_fail_and_stop_paths_prevent_feed_action_on_all_apps(tmp_path, monkeypatch, app, mode):
    now_t = datetime(2026, 12, 15, 14, 10, tzinfo=bench.WIB)
    actions: list[str] = []
    trace: list = []

    if app == "instagram":
        state = ["home"]

        def ig_elements(*, force_ocr=False):
            if mode == "captcha":
                return [Element(text="Confirm you're human", bounds=(40, 400, 900, 500))]
            if state[0] == "profile":
                return [
                    Element(text="wrong_ig_handle", resource_id="com.instagram.android:id/action_bar_title",
                            bounds=(40, 80, 500, 160)),
                    Element(text="Edit profile", bounds=(40, 400, 400, 480)),
                ]
            return [Element(text="Home", bounds=(40, 2200, 200, 2360), clickable=True)]

        raw_screen = SimpleNamespace(
            elements=ig_elements, detach=lambda: trace.append("detach"), size=lambda: (1080, 2400),
            human=SimpleNamespace(tap_point=lambda b: ((b[0] + b[2]) // 2, (b[1] + b[3]) // 2)),
        )

        class IGEntryWorker:
            package = "com.instagram.android"

            def __init__(self, driver):
                self.driver = driver
                self.spec = driver.spec
                self.phone = driver.phone
                self.screen = driver.screen
                self.poster = SimpleNamespace(
                    _open=lambda: actions.append("open"),
                    _tap_nav=lambda name: (actions.append(f"nav:{name}"), state.__setitem__(0, "profile"), True)[2],
                    _back_to_feed=lambda **_kw: actions.append("FORBIDDEN_FEED"),
                    _own_story_handle=lambda _els: None,
                )

            def _run_seed_phase(self):
                actions.append("FORBIDDEN_SEED")

        worker_cls = IGEntryWorker

    elif app == "tiktok":
        def tt_elements(*, force_ocr=False):
            if mode == "captcha":
                return [Element(text="Drag the slider to fit the puzzle", bounds=(40, 400, 900, 500))]
            return [Element(text="For You", bounds=(400, 100, 680, 180), clickable=True)]

        raw_screen = SimpleNamespace(
            elements=tt_elements, detach=lambda: trace.append("detach"), size=lambda: (1080, 2400),
            human=SimpleNamespace(tap_point=lambda b: ((b[0] + b[2]) // 2, (b[1] + b[3]) // 2)),
        )

        class TTEntryWorker:
            package = "com.zhiliaoapp.musically"

            def __init__(self, driver):
                self.driver = driver
                self.spec = driver.spec
                self.phone = driver.phone
                self.screen = driver.screen
                self.poster = SimpleNamespace(
                    _open=lambda: actions.append("open"),
                    _handle=lambda expected="": (actions.append(f"tt_handle:{expected}"), "@wrong_tt")[1],
                )

            def _return_to_foryou(self):
                actions.append("FORBIDDEN_FEED")

            def _run_seed_phase(self):
                actions.append("FORBIDDEN_SEED")

        worker_cls = TTEntryWorker

    else:
        def yt_elements(*, force_ocr=False):
            if mode == "logged_out":
                return [
                    Element(text="There was a problem signing in to your account", bounds=(40, 400, 900, 500)),
                    Element(text="Sign in", bounds=(40, 520, 300, 600), clickable=True),
                ]
            return [
                Element(text="vtubers", bounds=(40, 200, 400, 260)),
                Element(text="@wrong_yt_handle", bounds=(40, 270, 440, 330)),
                Element(desc="Home", bounds=(20, 2220, 200, 2380), clickable=True),
            ]

        raw_screen = SimpleNamespace(
            elements=yt_elements, detach=lambda: trace.append("detach"), size=lambda: (1080, 2400),
            tap_xy=lambda x, y, **_kw: actions.append(f"FORBIDDEN_TAP:{x},{y}"),
            human=SimpleNamespace(tap_point=lambda b: ((b[0] + b[2]) // 2, (b[1] + b[3]) // 2)),
        )

        class YTEntryWorker:
            package = "com.google.android.youtube"

            def __init__(self, driver):
                self.driver = driver
                self.spec = driver.spec
                self.phone = driver.phone
                self.screen = driver.screen
                self.poster = SimpleNamespace(
                    _open=lambda: actions.append("open"),
                    _open_you=lambda: actions.append("open_you"),
                    _channel_in=lambda els, _h: None if mode == "logged_out" else "vtubers",
                    _clear_dialog=lambda _els: False,
                    _back_to_feed=lambda: actions.append("FORBIDDEN_FEED"),
                )

            def _run_seed_phase(self):
                actions.append("FORBIDDEN_SEED")

        worker_cls = YTEntryWorker

    _make_live_env(
        monkeypatch, tmp_path / f"{app}_{mode}", app=app,
        worker_cls=worker_cls, raw_screen=raw_screen, trace=trace,
    )
    rep = bench.run_live(
        app, minutes=10.0, sample_feed=0, label=f"{app}_{mode}"[:20],
        out_dir=tmp_path / f"out_{app}_{mode}", allow_writes=False, vtubers_build_probe=True,
        now=lambda: now_t, sleep=lambda _s: None,
    )
    assert rep["seed_ok"] is False
    assert rep["cases"][0]["passed"] is False
    if mode == "wrong_handle":
        assert rep["cases"][0]["reason"] == "account_guard"
    else:
        assert rep["cases"][0]["reason"] in {"NeedsHuman", "NonRecoverableStop"}
    assert not any(a.startswith("FORBIDDEN_") for a in actions), f"unexpected feed/seed action: {actions}"
    assert ("switch", 0) in trace and trace[-1] == "release"


@pytest.mark.parametrize("app", ["instagram", "tiktok", "youtube"])
def test_real_entry_pass_path_verifies_exact_handle_before_feed_nav_on_all_apps(tmp_path, monkeypatch, app):
    now_t = datetime(2026, 12, 15, 14, 15, tzinfo=bench.WIB)
    actions: list[str] = []
    trace: list = []

    if app == "instagram":
        state = ["home"]

        def ig_els(*, force_ocr=False):
            if state[0] == "profile":
                return [
                    Element(text=bench.HANDLES["instagram"],
                            resource_id="com.instagram.android:id/action_bar_title",
                            bounds=(40, 80, 500, 160)),
                    Element(text="Edit profile", bounds=(40, 400, 400, 480)),
                ]
            return [Element(text="Home", bounds=(40, 2200, 200, 2360), clickable=True)]

        raw_screen = SimpleNamespace(
            elements=ig_els, detach=lambda: trace.append("detach"), size=lambda: (1080, 2400),
            human=SimpleNamespace(tap_point=lambda b: ((b[0] + b[2]) // 2, (b[1] + b[3]) // 2)),
        )

        class Worker:
            package = "com.instagram.android"

            def __init__(self, driver):
                self.driver, self.spec, self.phone, self.screen = driver, driver.spec, driver.phone, driver.screen
                self.poster = SimpleNamespace(
                    _open=lambda: actions.append("open"),
                    _tap_nav=lambda name: (actions.append(f"nav:{name}"), state.__setitem__(0, "profile"), True)[2],
                    _back_to_feed=lambda **_kw: actions.append("feed_nav"),
                    _own_story_handle=lambda _els: None,
                )

            def _run_seed_phase(self):
                actions.append("seed")

    elif app == "tiktok":
        raw_screen = SimpleNamespace(
            elements=lambda *, force_ocr=False: [Element(text="For You", bounds=(400, 100, 680, 180), clickable=True)],
            detach=lambda: trace.append("detach"), size=lambda: (1080, 2400),
            human=SimpleNamespace(tap_point=lambda b: ((b[0] + b[2]) // 2, (b[1] + b[3]) // 2)),
        )

        class Worker:
            package = "com.zhiliaoapp.musically"

            def __init__(self, driver):
                self.driver, self.spec, self.phone, self.screen = driver, driver.spec, driver.phone, driver.screen
                self.poster = SimpleNamespace(
                    _open=lambda: actions.append("open"),
                    _handle=lambda expected="": (actions.append("read_handle"), f"@{bench.HANDLES['tiktok']}")[1],
                )

            def _return_to_foryou(self):
                actions.append("feed_nav")

            def _run_seed_phase(self):
                actions.append("seed")

    else:
        you_els = [
            Element(text="vtubers", bounds=(40, 200, 400, 260)),
            Element(text=f"@{bench.HANDLES['youtube']}", bounds=(40, 270, 440, 330)),
            Element(desc="Home", bounds=(20, 2220, 200, 2380), clickable=True),
        ]
        raw_screen = SimpleNamespace(
            elements=lambda *, force_ocr=False: list(you_els),
            detach=lambda: trace.append("detach"), size=lambda: (1080, 2400),
            tap_xy=lambda *_a, **_kw: actions.append("feed_nav"),
            human=SimpleNamespace(tap_point=lambda b: ((b[0] + b[2]) // 2, (b[1] + b[3]) // 2)),
        )

        class Worker:
            package = "com.google.android.youtube"

            def __init__(self, driver):
                self.driver, self.spec, self.phone, self.screen = driver, driver.spec, driver.phone, driver.screen
                self.poster = SimpleNamespace(
                    _open=lambda: actions.append("open"),
                    _open_you=lambda: actions.append("open_you"),
                    _channel_in=lambda _els, _h: "vtubers",
                    _clear_dialog=lambda _els: False,
                    _back_to_feed=lambda: actions.append("feed_nav"),
                )

            def _run_seed_phase(self):
                actions.append("seed")

    _make_live_env(monkeypatch, tmp_path / f"pass_{app}", app=app, worker_cls=Worker, raw_screen=raw_screen, trace=trace)
    bench.run_live(
        app, minutes=8.0, sample_feed=0, label=f"ok_{app}", out_dir=tmp_path / f"out_{app}",
        allow_writes=False, vtubers_build_probe=True, now=lambda: now_t, sleep=lambda _s: None,
    )
    assert actions[0] == "open"
    assert "feed_nav" in actions and "seed" in actions
    assert actions.index("feed_nav") < actions.index("seed")
    assert ("switch", 0) in trace and trace[-1] == "release"


# -- 3. True zero-search feed-only: forbid inputs/submit, real ledger/event diff, organic feed -----


def test_feed_only_forbids_inputs_submit_and_search_taps_before_interaction(tmp_path, monkeypatch):
    now_t = datetime(2026, 12, 15, 14, 20, tzinfo=bench.WIB)
    blocked_checks = {}

    class TrySearchWorker:
        package = "com.instagram.android"

        def __init__(self, driver):
            self.driver = driver
            self.spec = driver.spec
            self.phone = driver.phone
            self.screen = driver.screen
            self.poster = SimpleNamespace(
                _open=self._check_before_interaction,
                _back_to_feed=lambda: None,
                _handle=lambda: bench.HANDLES["instagram"],
            )

        def _check_before_interaction(self):
            for name, fn in [
                ("type_text", lambda: self.screen.type_text("hololive")),
                ("set_text", lambda: self.screen.set_text("hololive")),
                ("clear_field", lambda: self.screen.clear_field()),
                ("submit_search", lambda: self.driver.submit_search()),
                ("tap_search_btn", lambda: self.screen.tap(
                    Element(desc="Search and explore", resource_id="com.instagram.android:id/search_tab",
                            bounds=(200, 2200, 400, 2360), clickable=True)
                )),
            ]:
                with pytest.raises(SessionCutoff) as exc_info:
                    fn()
                blocked_checks[name] = exc_info.value.reason_code

    _make_live_env(monkeypatch, tmp_path, app="instagram", worker_cls=TrySearchWorker)
    monkeypatch.setattr(bench, "sample_probe_feed", lambda *_a, **_kw: None)
    bench.run_live(
        "instagram", minutes=6.0, sample_feed=3, label="forbid", out_dir=tmp_path / "out",
        allow_writes=False, vtubers_build_probe=True, feed_only=True,
        now=lambda: now_t, sleep=lambda _s: None,
    )
    assert blocked_checks == {
        "type_text": "search_guard",
        "set_text": "search_guard",
        "clear_field": "search_guard",
        "submit_search": "search_guard",
        "tap_search_btn": "search_guard",
    }


def test_feed_only_fails_if_ledger_or_event_search_observed_never_fake_zeros(tmp_path, monkeypatch):
    now_t = datetime(2026, 12, 15, 14, 25, tzinfo=bench.WIB)

    for mode in ("ledger", "event"):
        wt = tmp_path / mode / "wt_data"
        ledger = wt / "sst-tmp" / "live_search_ledger.json"

        class SneakySearchWorker:
            package = "com.instagram.android"

            def __init__(self, driver):
                self.driver = driver
                self.spec = driver.spec
                self.phone = driver.phone
                self.screen = driver.screen
                self.poster = SimpleNamespace(
                    _open=lambda: None,
                    _back_to_feed=lambda: None,
                    _handle=lambda: bench.HANDLES["instagram"],
                )

        def sneaky_sample(worker, result, _limit, **_kw):
            if mode == "ledger":
                record_live_search("instagram", "hololive", mode="build_probe", ok=True,
                                   ledger_path=worker.driver.search_ledger_path, now=now_t)
            else:
                worker.driver.emit({"t": "search", "app": "instagram", "query": "hololive", "ok": True})
            result.feed_hits = 2
            result.feed_total = 2

        _make_live_env(monkeypatch, tmp_path / mode, app="instagram", worker_cls=SneakySearchWorker)
        monkeypatch.setattr(bench, "sample_probe_feed", sneaky_sample)
        rep = bench.run_live(
            "instagram", minutes=6.0, sample_feed=3, label=f"sneak_{mode}",
            out_dir=tmp_path / mode / "out", allow_writes=False, vtubers_build_probe=True,
            feed_only=True, now=lambda: now_t, sleep=lambda _s: None,
        )
        assert rep["cases"][0]["passed"] is False
        assert rep["nsf2_metrics"]["searches"] >= 1, f"must never report fake zero searches ({mode})"
        assert rep["cases"][0]["checkpoints"]["feed_only_searches_observed"] >= 1


def test_sample_probe_feed_requires_organic_player_dedups_canonical_ids_and_excludes_ads_chrome_residue(monkeypatch):
    # TikTok organic feed: two items with same author/caption but distinct post_time/music,
    # one exact duplicate, one ad, one search residue screen, one Following tab residue.
    tt_frames = [
        # 1. Real organic For You niche item A
        [
            Element(text="For You", bounds=(400, 100, 680, 180), selected=True),
            Element(resource_id="com.zhiliaoapp.musically:id/player_view", desc="Video", bounds=(0, 0, 1080, 2400)),
            Element(resource_id="com.zhiliaoapp.musically:id/title", text="@hololive_clip", bounds=(40, 1850, 500, 1910)),
            Element(resource_id="com.zhiliaoapp.musically:id/desc", text="hololive Pekora laugh", bounds=(40, 1920, 880, 2020)),
            Element(resource_id="com.zhiliaoapp.musically:id/tv_post_time", text="2d ago", bounds=(510, 1850, 660, 1910)),
            Element(resource_id="com.zhiliaoapp.musically:id/ptm", text="original sound - a", bounds=(40, 2040, 700, 2090)),
            Element(desc="Like video. 5K likes", bounds=(940, 1450, 1040, 1550)),
            Element(desc="Read or add comments. 100 comments", bounds=(940, 1600, 1040, 1700)),
        ],
        # 2. Exact duplicate of A -> deduplicated
        [
            Element(text="For You", bounds=(400, 100, 680, 180), selected=True),
            Element(resource_id="com.zhiliaoapp.musically:id/player_view", desc="Video", bounds=(0, 0, 1080, 2400)),
            Element(resource_id="com.zhiliaoapp.musically:id/title", text="@hololive_clip", bounds=(40, 1850, 500, 1910)),
            Element(resource_id="com.zhiliaoapp.musically:id/desc", text="hololive Pekora laugh", bounds=(40, 1920, 880, 2020)),
            Element(resource_id="com.zhiliaoapp.musically:id/tv_post_time", text="2d ago", bounds=(510, 1850, 660, 1910)),
            Element(resource_id="com.zhiliaoapp.musically:id/ptm", text="original sound - a", bounds=(40, 2040, 700, 2090)),
            Element(desc="Like video. 5K likes", bounds=(940, 1450, 1040, 1550)),
            Element(desc="Read or add comments. 100 comments", bounds=(940, 1600, 1040, 1700)),
        ],
        # 3. Sponsored ad -> excluded
        [
            Element(text="For You", bounds=(400, 100, 680, 180), selected=True),
            Element(text="Sponsored", bounds=(40, 1780, 240, 1830)),
            Element(resource_id="com.zhiliaoapp.musically:id/player_view", desc="Video", bounds=(0, 0, 1080, 2400)),
            Element(resource_id="com.zhiliaoapp.musically:id/title", text="@hololive_ad", bounds=(40, 1850, 500, 1910)),
            Element(resource_id="com.zhiliaoapp.musically:id/desc", text="hololive ad", bounds=(40, 1920, 880, 2020)),
            Element(desc="Like video. 5K likes", bounds=(940, 1450, 1040, 1550)),
        ],
        # 4. Search residue screen -> excluded
        [
            Element(text="For You", bounds=(400, 100, 680, 180), selected=True),
            Element(resource_id="com.zhiliaoapp.musically:id/i3_", text="hololive", bounds=(40, 80, 800, 150)),
            Element(resource_id="com.zhiliaoapp.musically:id/player_view", desc="Video", bounds=(0, 0, 1080, 2400)),
            Element(resource_id="com.zhiliaoapp.musically:id/title", text="@hololive_clip", bounds=(40, 1850, 500, 1910)),
            Element(resource_id="com.zhiliaoapp.musically:id/desc", text="hololive search residue", bounds=(40, 1920, 880, 2020)),
            Element(desc="Like video. 5K likes", bounds=(940, 1450, 1040, 1550)),
        ],
        # 5. Distinct organic For You item B (same author/caption, different post_time & music -> canonical ID differs!)
        [
            Element(text="For You", bounds=(400, 100, 680, 180), selected=True),
            Element(resource_id="com.zhiliaoapp.musically:id/player_view", desc="Video", bounds=(0, 0, 1080, 2400)),
            Element(resource_id="com.zhiliaoapp.musically:id/title", text="@hololive_clip", bounds=(40, 1850, 500, 1910)),
            Element(resource_id="com.zhiliaoapp.musically:id/desc", text="hololive Pekora laugh", bounds=(40, 1920, 880, 2020)),
            Element(resource_id="com.zhiliaoapp.musically:id/tv_post_time", text="5d ago", bounds=(510, 1850, 660, 1910)),
            Element(resource_id="com.zhiliaoapp.musically:id/ptm", text="original sound - b", bounds=(40, 2040, 700, 2090)),
            Element(desc="Like video. 5K likes", bounds=(940, 1450, 1040, 1550)),
            Element(desc="Read or add comments. 100 comments", bounds=(940, 1600, 1040, 1700)),
        ],
    ]
    # Confirm canonical IDs from 9c02b48 distinguish A vs B.
    assert stable_watch_id("tiktok", "hololive_clip", "hololive Pekora laugh", post_time="2d ago", music_text="original sound - a") != (
        stable_watch_id("tiktok", "hololive_clip", "hololive Pekora laugh", post_time="5d ago", music_text="original sound - b")
    )

    frame_iter = iter(tt_frames)
    driver = SimpleNamespace(check_environment=lambda: None, swipe_next_feed_item=lambda: None)
    gate = SimpleNamespace(
        driver=driver, platform="tiktok",
        read=lambda: next(frame_iter),
        screen=SimpleNamespace(size=lambda: (1080, 2400)),
        tap=lambda *_a, **_kw: True,
    )
    worker = SimpleNamespace(
        poster=SimpleNamespace(_back_to_feed=lambda: None),
        _on_foryou=lambda els: any(e.text == "For You" and e.selected for e in els),
        _extract_meta=lambda els: (
            next((e.text for e in els if e.resource_id.endswith(":id/title")), ""),
            next((e.text for e in els if e.resource_id.endswith(":id/desc")), ""),
        ),
    )
    monkeypatch.setattr(bench, "PhoneGateReader", lambda _w: gate)
    res = bench.CaseResult("tt_org", "tiktok", "feed")
    bench.sample_probe_feed(worker, res, 5, require_organic_surface=True)
    assert (res.feed_hits, res.feed_total) == (2, 2)
    assert res.checkpoints["organic_feed_confirmed"] is True


# -- 4. GuardedScreen + YouTube channel route vs blank 2x2 Litho grid blocker ----------------------


def test_guarded_screen_never_bypasses_blank_unlabeled_litho_grid_tile():
    blank_tile = Element(text="", desc="", resource_id="", bounds=(12, 320, 528, 1210), enabled=True, clickable=False)
    results_container = Element(
        text="", desc="", resource_id="com.google.android.youtube:id/results",
        bounds=(0, 260, 1080, 2240), enabled=True, clickable=False,
    )
    taps = []
    raw = SimpleNamespace(
        elements=lambda *, force_ocr=False: [results_container, blank_tile],
        tap_xy=lambda x, y, **_kw: taps.append((x, y)),
        human=SimpleNamespace(tap_point=lambda b: ((b[0] + b[2]) // 2, (b[1] + b[3]) // 2)),
    )
    screen = bench.GuardedScreen(raw, lambda: None, lambda *_a, **_kw: None, allow_writes=False)
    with pytest.raises(SessionCutoff, match="visible target"):
        screen.tap(blank_tile)
    assert taps == []


def test_youtube_channel_route_works_through_guarded_screen_with_real_clickable_targets(tmp_path):
    """Verify YouTube channel route (search -> Channels -> channel -> Shorts/Videos -> player) passes GuardedScreen."""
    clock = SimClock()
    state = ["home"]
    tapped_labels: list[str] = []

    def elements_for_state():
        if state[0] == "home":
            return [
                Element(desc="Search", resource_id="com.google.android.youtube:id/menu_item_1",
                        bounds=(820, 80, 960, 180), clickable=True),
                Element(desc="Home", bounds=(20, 2220, 220, 2380), clickable=True, selected=True),
            ]
        if state[0] == "search_input":
            return [
                Element(text="", resource_id="com.google.android.youtube:id/search_edit_text",
                        bounds=(140, 80, 960, 180), clickable=True),
            ]
        if state[0] == "results":
            return [
                Element(text="hololive official", resource_id="com.google.android.youtube:id/search_query",
                        bounds=(140, 80, 900, 160), clickable=True),
                Element(text="Channels", bounds=(300, 190, 520, 260), clickable=True),
                Element(text="hololive ホロライブ - VTuber Group", desc="@hololive • 2.5M subscribers",
                        bounds=(40, 320, 1040, 540), clickable=True),
            ]
        if state[0] == "channel":
            return [
                Element(text="hololive ホロライブ - VTuber Group", bounds=(40, 200, 900, 280)),
                Element(text="@hololive", bounds=(40, 290, 400, 350)),
                Element(text="Shorts", bounds=(240, 620, 420, 700), clickable=True),
                Element(text="Videos", bounds=(60, 620, 220, 700), clickable=True),
                Element(text="hololive clip 1 - Shorts", desc="hololive clip 1 - Shorts",
                        resource_id="com.google.android.youtube:id/reel_item",
                        bounds=(40, 760, 520, 1460), clickable=True),
            ]
        return [
            Element(resource_id="com.google.android.youtube:id/reel_player_page_container", bounds=(0, 0, 1080, 2400)),
            Element(desc="Pause video", bounds=(480, 1100, 600, 1220), clickable=True),
            Element(text="@hololive", bounds=(40, 1850, 400, 1910)),
            Element(text="hololive clip 1 official", bounds=(40, 1920, 900, 2020)),
            Element(desc="Like this video", bounds=(940, 1500, 1040, 1600), clickable=True),
        ]

    class FakeChannelRawScreen:
        human = SimpleNamespace(tap_point=lambda b: ((b[0] + b[2]) // 2, (b[1] + b[3]) // 2))

        def size(self):
            return (1080, 2400)

        def elements(self, *, force_ocr=False):
            return elements_for_state()

        def dump_xml(self):
            if state[0] == "search_input":
                return (
                    '<hierarchy><node resource-id="com.google.android.youtube:id/search_edit_text" '
                    'focused="true" enabled="true"/></hierarchy>'
                )
            return "<hierarchy/>"

        def tap_xy(self, x, y, **_kw):
            for el in elements_for_state():
                if el.bounds[0] <= x < el.bounds[2] and el.bounds[1] <= y < el.bounds[3]:
                    tapped_labels.append(el.text or el.desc)
                    if el.desc == "Search":
                        state[0] = "search_input"
                    elif el.text == "Channels":
                        state[0] = "results"
                    elif "@hololive" in (el.desc or ""):
                        state[0] = "channel"
                    elif "reel_item" in el.resource_id:
                        state[0] = "player"
                    return

        def clear_field(self, **_kw):
            return None

        def type_text(self, _txt, **_kw):
            return None

        def press_back(self):
            return None

    phone = SimpleNamespace(
        serial=PINNED_USB_SERIAL,
        expected_model=PINNED_MODEL,
        shell=lambda cmd, **_kw: (state.__setitem__(0, "results") if cmd == "input keyevent 66" else None) or "",
        battery=lambda: SimpleNamespace(temperature_c=35.0, level=90),
    )
    screen = bench.GuardedScreen(FakeChannelRawScreen(), lambda: None, lambda *_a, **_kw: None, allow_writes=False)
    spec = build_vtubers_spec("youtube")
    driver = bench.ProbeDriver(
        spec, phone, screen, lambda _ev: None, verify=lambda: None, allow_writes=False,
        search_ledger_path=tmp_path / "ledger.json", clock=clock.now, sleep=clock.sleep,
    )
    driver.app_package = "com.google.android.youtube"
    # Walk the clickable channel route targets through GuardedScreen + ProbeDriver.
    search_btn = next(e for e in screen.elements() if e.desc == "Search")
    screen.tap(search_btn)
    screen.clear_field()
    screen.type_text("hololive official")
    driver.submit_search()
    channels_chip = next(e for e in screen.elements() if e.text == "Channels")
    screen.tap(channels_chip)
    chan_row = next(e for e in screen.elements() if "@hololive" in (e.desc or ""))
    screen.tap(chan_row)
    short_tile = next(e for e in screen.elements() if e.resource_id.endswith(":id/reel_item"))
    screen.tap(short_tile)
    assert state[0] == "player"
    assert tapped_labels == ["Search", "Channels", "hololive ホロライブ - VTuber Group", "hololive clip 1 - Shorts"]

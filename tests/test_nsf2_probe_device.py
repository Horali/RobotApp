"""Fail-closed offline tests for [NSF2] strict pinned-USB probe device and identity-first account check."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from robotapp import adb as adb_mod
from robotapp import reconnect as rec_mod
from robotapp.adb import AdbError, AdbLinkLostError, AdbPhone
from robotapp.errors import NeedsHuman, NonRecoverableStop
from robotapp.ui import Element
from robotapp.warmup.base import SessionCutoff
from robotapp.warmup.probe_device import (
    PINNED_HANDLES,
    PINNED_MODEL,
    PINNED_USB_SERIAL,
    PINNED_USER,
    POSTER_OPEN_IMPLICIT_FEED_NOTES,
    PinnedUsbAdbPhone,
    discover_pinned_usb_serial,
    open_pinned_usb_phone,
    select_pinned_usb_serial,
    verify_probe_account,
)

VALID_USB_INVENTORY = (
    "List of devices attached\n"
    f"{PINNED_USB_SERIAL} device product:X6815D-GL model:{PINNED_MODEL} device:Infinix-X6815D transport_id:4\n"
)


def _ok_guard():
    return SimpleNamespace(check=lambda _action="": None)


# -- 1. Strict `adb devices -l` USB pinning --------------------------------------------------------


def test_select_pinned_usb_accepts_only_exact_usb_row():
    assert select_pinned_usb_serial(VALID_USB_INVENTORY) == PINNED_USB_SERIAL


@pytest.mark.parametrize(
    "extra_row",
    [
        f"192.168.1.52:5555 device model:{PINNED_MODEL} transport_id:2",
        f"adb-{PINNED_USB_SERIAL}-5g4Eab._adb-tls-connect._tcp device model:{PINNED_MODEL} transport_id:3",
        "R5CY123456 device model:SM_S936B transport_id:1",
        f"9999999999999999 device model:{PINNED_MODEL} transport_id:6",
    ],
)
def test_select_pinned_usb_ignores_unrelated_rows_when_exact_pin_unambiguous(extra_row):
    inventory = (
        "List of devices attached\n"
        f"{extra_row}\n"
        f"{PINNED_USB_SERIAL} device product:X6815D-GL model:{PINNED_MODEL} device:Infinix-X6815D transport_id:4\n"
    )
    assert select_pinned_usb_serial(inventory) == PINNED_USB_SERIAL


@pytest.mark.parametrize(
    "inventory,expected_fragment",
    [
        ("List of devices attached\n\n", "no connected"),
        (
            f"List of devices attached\n192.168.1.52:5555 device model:{PINNED_MODEL} transport_id:2\n",
            "wireless",
        ),
        (
            f"List of devices attached\nadb-{PINNED_USB_SERIAL}-5g4Eab._adb-tls-connect._tcp device model:{PINNED_MODEL}\n",
            "wireless",
        ),
        (
            "List of devices attached\nR5CY123456 device model:SM_S936B transport_id:1\n",
            "forbidden",
        ),
        (
            f"List of devices attached\n9999999999999999 device model:{PINNED_MODEL} transport_id:3\n",
            "foreign USB",
        ),
        (
            "List of devices attached\n"
            f"{PINNED_USB_SERIAL} device model:{PINNED_MODEL} transport_id:4\n"
            f"adb-{PINNED_USB_SERIAL}-5g4Eab._adb-tls-connect._tcp device model:SM_S936B transport_id:5\n",
            "contradictory",
        ),
        (
            "List of devices attached\n"
            f"{PINNED_USB_SERIAL} device model:{PINNED_MODEL} transport_id:4\n"
            f"{PINNED_USB_SERIAL} offline model:{PINNED_MODEL} transport_id:5\n",
            "conflicting",
        ),
        (
            f"List of devices attached\n{PINNED_USB_SERIAL} offline model:{PINNED_MODEL}\n",
            "state 'offline'",
        ),
        (
            f"List of devices attached\n{PINNED_USB_SERIAL} unauthorized model:{PINNED_MODEL}\n",
            "state 'unauthorized'",
        ),
        (
            f"List of devices attached\n{PINNED_USB_SERIAL} device product:X6815D-GL\n",
            "does not match",
        ),
        (
            f"List of devices attached\n{PINNED_USB_SERIAL} device model:Infinix_X6815C\n",
            "does not match",
        ),
        (
            f"List of devices attached\n{PINNED_USB_SERIAL} device model:{PINNED_MODEL} model:OtherModel\n",
            "does not match",
        ),
    ],
)
def test_select_pinned_usb_rejects_wireless_foreign_conflicting_and_bad_rows(inventory, expected_fragment):
    with pytest.raises(SessionCutoff) as exc_info:
        select_pinned_usb_serial(inventory)
    assert exc_info.value.reason_code == "device_guard"
    assert expected_fragment in str(exc_info.value)


def test_discover_and_open_ignore_recovery_cache_and_never_infer_serial(monkeypatch, tmp_path):
    # Poisoned/populated transports.json must never be read or written by strict build probes.
    cache_file = tmp_path / "transports.json"
    cache_file.write_text(
        json.dumps(
            {
                "transports": [
                    f"adb-{PINNED_USB_SERIAL}-5g4Eab._adb-tls-connect._tcp",
                    "192.168.1.52:5555",
                ],
                "device_model": PINNED_MODEL,
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(
        rec_mod,
        "load_transport_cache",
        lambda *_a, **_kw: (_ for _ in ()).throw(AssertionError("cache read forbidden")),
    )
    monkeypatch.setattr(
        rec_mod,
        "save_transport_cache",
        lambda *_a, **_kw: (_ for _ in ()).throw(AssertionError("cache write forbidden")),
    )

    cmds: list[list[str]] = []

    def fake_run(cmd, **_kw):
        cmds.append(list(cmd))
        shell_cmd = " ".join(cmd[4:]) if len(cmd) >= 5 and cmd[3] == "shell" else ""
        if shell_cmd == "getprop ro.serialno":
            return SimpleNamespace(returncode=0, stdout=f"{PINNED_USB_SERIAL}\n", stderr="")
        if shell_cmd == "getprop ro.product.model":
            return SimpleNamespace(returncode=0, stdout=f"{PINNED_MODEL}\n", stderr="")
        return SimpleNamespace(returncode=0, stdout=VALID_USB_INVENTORY, stderr="")

    monkeypatch.setattr(adb_mod.subprocess, "run", fake_run)
    phone = open_pinned_usb_phone(Path("adb"), _ok_guard())
    assert isinstance(phone, PinnedUsbAdbPhone)
    assert phone.serial == PINNED_USB_SERIAL
    assert phone.expected_model == PINNED_MODEL
    assert phone.transport_cache is None
    assert phone.transports == [PINNED_USB_SERIAL]
    assert phone._verify_identity_on_relink is True
    assert cmds[0] == ["adb", "devices", "-l"]
    assert ["adb", "-s", PINNED_USB_SERIAL, "shell", "getprop ro.serialno"] in cmds
    assert ["adb", "-s", PINNED_USB_SERIAL, "shell", "getprop ro.product.model"] in cmds


def test_discover_fails_closed_when_only_wireless_exists_despite_cache(monkeypatch):
    monkeypatch.setattr(
        adb_mod.subprocess,
        "run",
        lambda cmd, **_kw: SimpleNamespace(
            returncode=0,
            stdout=f"List of devices attached\n192.168.1.52:5555 device model:{PINNED_MODEL}\n",
            stderr="",
        ),
    )
    with pytest.raises(SessionCutoff) as exc_info:
        discover_pinned_usb_serial(Path("adb"))
    assert exc_info.value.reason_code == "device_guard"


# -- 2. `PinnedUsbAdbPhone` invariants, no Wi-Fi sync, strict relink, stock untouched -------------


def test_pinned_phone_rejects_wireless_cache_and_disables_wifi_sync(tmp_path):
    with pytest.raises(SessionCutoff):
        PinnedUsbAdbPhone(Path("adb"), "192.168.1.52:5555", _ok_guard())
    with pytest.raises(SessionCutoff):
        PinnedUsbAdbPhone(Path("adb"), PINNED_USB_SERIAL, _ok_guard(), transport_cache=tmp_path / "transports.json")
    with pytest.raises(SessionCutoff):
        PinnedUsbAdbPhone(Path("adb"), PINNED_USB_SERIAL, _ok_guard(), expected_model="SM_S936B")
    with pytest.raises(SessionCutoff):
        PinnedUsbAdbPhone(Path("adb"), PINNED_USB_SERIAL, _ok_guard(), transports=("192.168.1.52:5555",))

    phone = PinnedUsbAdbPhone(Path("adb"), PINNED_USB_SERIAL, _ok_guard())
    phone.register_transport("192.168.1.52:5555")
    phone.register_transport("R5CY123456")
    assert phone.transports == [PINNED_USB_SERIAL]

    wifi_res = phone.sync_wifi_if_needed(force=True)
    assert wifi_res["ok"] is False
    assert wifi_res["action"] == "disabled_pinned_usb"

    # Tampering with serial fails closed before any subprocess runs.
    phone.serial = "192.168.1.52:5555"
    with pytest.raises(SessionCutoff) as exc_info:
        phone.shell("am get-current-user")
    assert exc_info.value.reason_code == "device_guard"


def test_pinned_phone_forbids_pm_clear_and_uninstall(monkeypatch):
    monkeypatch.setattr(
        adb_mod.subprocess,
        "run",
        lambda *_a, **_kw: (_ for _ in ()).throw(AssertionError("destructive ADB command must not run")),
    )
    phone = PinnedUsbAdbPhone(Path("adb"), PINNED_USB_SERIAL, _ok_guard())
    for cmd in (
        "pm clear --user 11 com.instagram.android",
        "pm uninstall --user 11 com.zhiliaoapp.musically",
    ):
        with pytest.raises(SessionCutoff) as exc_info:
            phone.shell(cmd)
        assert exc_info.value.reason_code == "device_guard"
    with pytest.raises(SessionCutoff) as exc_info:
        phone._run(["uninstall", "com.google.android.youtube"])
    assert exc_info.value.reason_code == "device_guard"


def test_pinned_phone_relink_retries_only_exact_usb_and_recovers(monkeypatch):
    # Stock Reconnector must never be invoked by PinnedUsbAdbPhone.
    monkeypatch.setattr(
        rec_mod,
        "Reconnector",
        lambda *_a, **_kw: (_ for _ in ()).throw(AssertionError("Reconnector forbidden on pinned USB")),
    )
    now_t = [100.0]

    def clock():
        return now_t[0]

    def sleep(dt):
        now_t[0] += float(dt)

    calls: list[list[str]] = []
    shell_attempts = [0]
    inventory_polls = [0]

    def fake_run(cmd, **_kw):
        calls.append(list(cmd))
        if cmd[1:] == ["devices", "-l"]:
            inventory_polls[0] += 1
            if inventory_polls[0] == 1:
                out = f"List of devices attached\n{PINNED_USB_SERIAL} offline model:{PINNED_MODEL}\n"
            else:
                out = VALID_USB_INVENTORY
            return SimpleNamespace(returncode=0, stdout=out, stderr="")
        assert cmd[1:3] == ["-s", PINNED_USB_SERIAL], f"contacted wrong device: {cmd}"
        shell_attempts[0] += 1
        if shell_attempts[0] == 1:
            return SimpleNamespace(returncode=1, stdout=b"", stderr=b"adb.exe: device offline")
        return SimpleNamespace(returncode=0, stdout=b"11\n", stderr=b"")

    monkeypatch.setattr(adb_mod.subprocess, "run", fake_run)
    phone = PinnedUsbAdbPhone(
        Path("adb"),
        PINNED_USB_SERIAL,
        _ok_guard(),
        clock=clock,
        sleep=sleep,
        relink_poll_s=0.2,
        relink_max_attempts=3,
    )
    assert phone.current_user() == 11
    assert phone.serial == PINNED_USB_SERIAL
    assert phone.transports == [PINNED_USB_SERIAL]
    assert inventory_polls[0] == 2
    assert not any("connect" in c or "mdns" in c or "tcpip" in c for c in calls)


def test_pinned_phone_relink_ignores_unrelated_rows_and_rejects_contradictory_retry(monkeypatch):
    monkeypatch.setattr(
        rec_mod,
        "Reconnector",
        lambda *_a, **_kw: (_ for _ in ()).throw(AssertionError("Reconnector forbidden on pinned USB")),
    )
    now_t = [50.0]

    def clock():
        return now_t[0]

    def sleep(dt):
        now_t[0] += float(dt)

    mixed_valid = (
        "List of devices attached\n"
        "R5CY123456 device model:SM_S936B transport_id:1\n"
        f"192.168.1.52:5555 device model:{PINNED_MODEL} transport_id:2\n"
        f"{PINNED_USB_SERIAL} device model:{PINNED_MODEL} transport_id:4\n"
    )
    contradictory = (
        "List of devices attached\n"
        f"{PINNED_USB_SERIAL} device model:{PINNED_MODEL} transport_id:4\n"
        f"{PINNED_USB_SERIAL} offline model:{PINNED_MODEL} transport_id:5\n"
    )
    polls = [0]
    shell_calls = [0]

    def fake_run(cmd, **_kw):
        if cmd[1:] == ["devices", "-l"]:
            polls[0] += 1
            return SimpleNamespace(returncode=0, stdout=contradictory if polls[0] == 1 else mixed_valid, stderr="")
        assert cmd[1:3] == ["-s", PINNED_USB_SERIAL], f"contacted wrong device: {cmd}"
        shell_calls[0] += 1
        if shell_calls[0] == 1:
            return SimpleNamespace(returncode=1, stdout=b"", stderr=b"adb.exe: device offline")
        return SimpleNamespace(returncode=0, stdout=b"11\n", stderr=b"")

    monkeypatch.setattr(adb_mod.subprocess, "run", fake_run)
    phone = PinnedUsbAdbPhone(
        Path("adb"), PINNED_USB_SERIAL, _ok_guard(),
        clock=clock, sleep=sleep, relink_poll_s=0.1, relink_max_attempts=3,
    )
    assert phone.current_user() == 11
    assert polls[0] == 2


def test_pinned_phone_relink_fails_closed_on_wireless_or_foreign_device(monkeypatch):
    monkeypatch.setattr(
        rec_mod,
        "Reconnector",
        lambda *_a, **_kw: (_ for _ in ()).throw(AssertionError("Reconnector forbidden on pinned USB")),
    )
    now_t = [0.0]

    def clock():
        return now_t[0]

    def sleep(dt):
        now_t[0] += float(dt)

    calls: list[list[str]] = []

    def fake_run(cmd, **_kw):
        calls.append(list(cmd))
        if cmd[1:] == ["devices", "-l"]:
            # Only wireless Infinix and a foreign Samsung are visible — must NEVER contact either.
            out = (
                "List of devices attached\n"
                f"192.168.1.52:5555 device model:{PINNED_MODEL}\n"
                "R5CY123456 device model:SM_S936B\n"
            )
            return SimpleNamespace(returncode=0, stdout=out, stderr="")
        assert cmd[1:3] == ["-s", PINNED_USB_SERIAL], f"contacted non-pinned device: {cmd}"
        return SimpleNamespace(returncode=1, stdout=b"", stderr=b"adb.exe: device offline")

    monkeypatch.setattr(adb_mod.subprocess, "run", fake_run)
    phone = PinnedUsbAdbPhone(
        Path("adb"),
        PINNED_USB_SERIAL,
        _ok_guard(),
        link_dead_limit_s=5.0,
        clock=clock,
        sleep=sleep,
        relink_poll_s=1.0,
        relink_max_attempts=2,
    )
    with pytest.raises((AdbError, AdbLinkLostError)):
        phone.shell("dumpsys battery")

    assert phone.serial == PINNED_USB_SERIAL
    assert phone.transports == [PINNED_USB_SERIAL]
    for cmd in calls:
        if "-s" in cmd:
            assert cmd[cmd.index("-s") + 1] == PINNED_USB_SERIAL
    # Stock AdbPhone class itself was never monkeypatched.
    assert AdbPhone._relink is not PinnedUsbAdbPhone._relink
    assert AdbPhone.sync_wifi_if_needed is not PinnedUsbAdbPhone.sync_wifi_if_needed


# -- 3. Identity-first `verify_probe_account` for IG / TT / YT and human stops ---------------------


def _make_spec(platform: str, user: int = PINNED_USER, handle: str | None = None):
    return SimpleNamespace(
        platform=platform,
        user=user,
        account_handle=PINNED_HANDLES[platform] if handle is None else handle,
    )


def _make_phone(user: int = PINNED_USER):
    return SimpleNamespace(shell=lambda cmd: str(user) if cmd == "am get-current-user" else "")


def test_wrong_and_missing_tt_handle_stop_with_zero_feed_action():
    actions: list[str] = []

    def _mk_tt_worker(returned_handle):
        driver = SimpleNamespace(
            phone=_make_phone(PINNED_USER),
            screen=SimpleNamespace(elements=lambda: [Element(text="For You")]),
            check_environment=lambda _els=None: actions.append("check_env"),
        )
        return SimpleNamespace(
            spec=_make_spec("tiktok"),
            driver=driver,
            phone=driver.phone,
            screen=driver.screen,
            poster=SimpleNamespace(
                _handle=lambda expected="": (actions.append(f"tt_handle:{expected}"), returned_handle)[1]
            ),
            _return_to_foryou=lambda: actions.append("tt_return_to_foryou"),
        )

    for bad in ("@wrong_vtuber", "", None):
        actions.clear()
        worker = _mk_tt_worker(bad)
        with pytest.raises(SessionCutoff) as exc_info:
            verify_probe_account(worker)
        assert exc_info.value.reason_code == "account_guard"
        assert "tt_return_to_foryou" not in actions
        assert actions == ["check_env", f"tt_handle:{PINNED_HANDLES['tiktok']}"]


def test_allowed_exact_tt_handle_verifies_before_return_to_foryou():
    actions: list[str] = []
    driver = SimpleNamespace(
        phone=_make_phone(PINNED_USER),
        screen=SimpleNamespace(elements=lambda: [Element(text="For You")]),
        check_environment=lambda _els=None: actions.append("check_env"),
    )
    worker = SimpleNamespace(
        spec=_make_spec("tiktok"),
        driver=driver,
        phone=driver.phone,
        screen=driver.screen,
        poster=SimpleNamespace(
            _handle=lambda expected="": (actions.append(f"tt_handle:{expected}"), f"@{PINNED_HANDLES['tiktok']}")[1]
        ),
        _return_to_foryou=lambda: actions.append("tt_return_to_foryou"),
    )

    got = verify_probe_account(worker)
    assert got == f"@{PINNED_HANDLES['tiktok']}"
    assert actions == ["check_env", f"tt_handle:{PINNED_HANDLES['tiktok']}", "tt_return_to_foryou"]


def test_instagram_identity_only_wrong_handle_never_calls_back_to_feed_and_exact_allows_nav():
    for profile_handle, should_pass in (("wrong_ig_user", False), (PINNED_HANDLES["instagram"], True)):
        actions: list[str] = []
        state = ["home"]

        def elements_fn():
            if state[0] == "profile":
                return [
                    Element(
                        text=profile_handle,
                        resource_id="com.instagram.android:id/action_bar_title",
                        bounds=(40, 80, 500, 160),
                    ),
                    Element(text="Edit profile", bounds=(40, 400, 400, 480)),
                ]
            return [Element(text="Home", bounds=(40, 2200, 200, 2360))]

        screen = SimpleNamespace(elements=elements_fn, size=lambda: (1080, 2400))
        driver = SimpleNamespace(
            phone=_make_phone(PINNED_USER),
            screen=screen,
            check_environment=lambda _els=None: actions.append("check_env"),
        )
        poster = SimpleNamespace(
            _tap_nav=lambda name: (actions.append(f"tap_nav:{name}"), state.__setitem__(0, "profile"), True)[2],
            _back_to_feed=lambda initial_elements=None: actions.append("back_to_feed"),
            _own_story_handle=lambda _els: None,
        )
        worker = SimpleNamespace(
            spec=_make_spec("instagram"),
            driver=driver,
            phone=driver.phone,
            screen=screen,
            poster=poster,
        )

        if should_pass:
            assert verify_probe_account(worker) == PINNED_HANDLES["instagram"]
            assert actions == ["check_env", "tap_nav:Profile", "check_env", "back_to_feed"]
        else:
            with pytest.raises(SessionCutoff) as exc_info:
                verify_probe_account(worker)
            assert exc_info.value.reason_code == "account_guard"
            assert "back_to_feed" not in actions
            assert actions == ["check_env", "tap_nav:Profile", "check_env"]


def test_youtube_identity_only_wrong_handle_never_taps_home_and_exact_allows_nav():
    for yt_handle, should_pass in (("@wrongyt", False), (f"@{PINNED_HANDLES['youtube']}", True)):
        actions: list[str] = []
        home_tab = Element(desc="Home", bounds=(20, 2220, 200, 2380), clickable=True)
        you_elements = [
            Element(text="vtubers", bounds=(40, 200, 400, 260)),
            Element(text=yt_handle, bounds=(40, 270, 420, 330)),
            Element(text="View channel", bounds=(40, 340, 320, 400), clickable=True),
            home_tab,
        ]
        screen = SimpleNamespace(elements=lambda: you_elements, size=lambda: (1080, 2400))
        driver = SimpleNamespace(
            phone=_make_phone(PINNED_USER),
            screen=screen,
            check_environment=lambda _els=None: actions.append("check_env"),
            safe_tap=lambda el: (actions.append(f"safe_tap:{el.desc or el.text}"), True)[1],
            sleep=lambda _s: None,
        )
        poster = SimpleNamespace(
            _open_you=lambda: actions.append("open_you"),
            _channel_in=lambda _els, _h: "vtubers",
            _clear_dialog=lambda _els: False,
            _back_to_feed=lambda: actions.append("back_to_feed"),
        )
        worker = SimpleNamespace(
            spec=_make_spec("youtube"),
            driver=driver,
            phone=driver.phone,
            screen=screen,
            poster=poster,
        )

        if should_pass:
            assert verify_probe_account(worker) == f"@{PINNED_HANDLES['youtube']}"
            assert actions == ["check_env", "open_you", "check_env", "safe_tap:Home"]
        else:
            with pytest.raises(SessionCutoff) as exc_info:
                verify_probe_account(worker)
            assert exc_info.value.reason_code == "account_guard"
            assert "safe_tap:Home" not in actions
            assert "back_to_feed" not in actions
            assert actions == ["check_env", "open_you", "check_env"]


def test_verify_probe_account_propagates_human_stops_and_rejects_wrong_user():
    taps: list[str] = []

    def raise_captcha(_els=None):
        raise NeedsHuman("captcha on screen")

    captcha_worker = SimpleNamespace(
        spec=_make_spec("tiktok"),
        driver=SimpleNamespace(
            phone=_make_phone(PINNED_USER),
            screen=SimpleNamespace(elements=lambda: [Element(text="Drag the slider")]),
            check_environment=raise_captcha,
        ),
        poster=SimpleNamespace(_handle=lambda **_kw: taps.append("handle")),
        _return_to_foryou=lambda: taps.append("return_to_foryou"),
    )
    with pytest.raises(NeedsHuman):
        verify_probe_account(captcha_worker)
    assert taps == []

    # YouTube logged-out stops with NonRecoverableStop and zero Home tap.
    yt_actions: list[str] = []
    yt_logged_out = SimpleNamespace(
        spec=_make_spec("youtube"),
        driver=SimpleNamespace(
            phone=_make_phone(PINNED_USER),
            screen=SimpleNamespace(elements=lambda: [Element(text="Sign in")], size=lambda: (1080, 2400)),
            check_environment=lambda _els=None: None,
            safe_tap=lambda el: yt_actions.append(f"tap:{el.text}"),
            sleep=lambda _s: None,
        ),
        poster=SimpleNamespace(
            _open_you=lambda: yt_actions.append("open_you"),
            _channel_in=lambda _els, _h: None,
            _clear_dialog=lambda _els: False,
            _back_to_feed=lambda: yt_actions.append("back_to_feed"),
        ),
    )
    with pytest.raises(NonRecoverableStop) as stop_exc:
        verify_probe_account(yt_logged_out)
    assert stop_exc.value.kind == "logged_out"
    assert "back_to_feed" not in yt_actions

    # Wrong Android user fails closed before touching UI.
    wrong_user_worker = SimpleNamespace(
        spec=_make_spec("instagram", user=PINNED_USER),
        driver=SimpleNamespace(
            phone=_make_phone(0),
            screen=SimpleNamespace(elements=lambda: (_ for _ in ()).throw(AssertionError("UI read forbidden"))),
        ),
        poster=SimpleNamespace(_handle=lambda: (_ for _ in ()).throw(AssertionError("handle read forbidden"))),
    )
    with pytest.raises(SessionCutoff) as user_exc:
        verify_probe_account(wrong_user_worker)
    assert user_exc.value.reason_code == "user_guard"

    # Implicit poster._open notes exist for all three platforms.
    assert set(POSTER_OPEN_IMPLICIT_FEED_NOTES) == {"instagram", "tiktok", "youtube"}


def test_verify_u2_binding_rejects_serial_drift_and_dead_size():
    from robotapp.warmup.probe_device import verify_u2_binding

    detached: list[str] = []
    phone = SimpleNamespace(serial=PINNED_USB_SERIAL)
    ok_screen = SimpleNamespace(serial=PINNED_USB_SERIAL, size=lambda: (1080, 2460), detach=lambda: detached.append("ok"))
    assert verify_u2_binding(ok_screen, phone, expected_serial=PINNED_USB_SERIAL) == (1080, 2460)
    assert detached == []

    bad_serial_screen = SimpleNamespace(serial="R5CY123456", size=lambda: (1080, 2460), detach=lambda: detached.append("serial"))
    with pytest.raises(SessionCutoff) as exc1:
        verify_u2_binding(bad_serial_screen, phone, expected_serial=PINNED_USB_SERIAL)
    assert exc1.value.reason_code == "device_guard"
    assert detached == ["serial"]

    dead_screen = SimpleNamespace(
        serial=PINNED_USB_SERIAL,
        size=lambda: (_ for _ in ()).throw(RuntimeError("u2 dead")),
        detach=lambda: detached.append("dead"),
    )
    with pytest.raises(SessionCutoff) as exc2:
        verify_u2_binding(dead_screen, phone, expected_serial=PINNED_USB_SERIAL)
    assert exc2.value.reason_code == "device_guard"
    assert detached == ["serial", "dead"]

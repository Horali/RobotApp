"""Finding the phone again after a reboot (PLAN section 9, step 2), against a fake adb.

The fake adb is a small script that answers `devices`, `connect` and `mdns services` from a state
file, so the ordering (configured serial, then mDNS, then the cable fallback) is tested without a
phone — the same way FakePhone tests everything else.
"""

import json
import subprocess
import sys
from pathlib import Path

import pytest

from robotapp.reconnect import Reconnector, parse_mdns


SERVICES_OUTPUT = (
    "List of discovered mdns services\n"
    "adb-0953925324001286-5g4Eab\t_adb-tls-connect._tcp\t192.168.1.8:46841\n"
    "adb-tls-pairing._tcp\t_adb-tls-pairing._tcp\t192.168.1.8:46839\n"
)


def test_mdns_rows_are_parsed_and_filtered() -> None:
    services = parse_mdns(SERVICES_OUTPUT)
    assert len(services) == 2
    connect = [s for s in services if s.kind == "_adb-tls-connect._tcp"]
    assert connect and connect[0].address == "192.168.1.8:46841"


def test_mdns_noise_is_ignored() -> None:
    assert parse_mdns("List of discovered mdns services\n\nsome garbage\n") == []
    assert parse_mdns("") == []


class FakeAdb:
    """A tiny adb: the state (which serials are connected) lives in a JSON file."""

    def __init__(self, path: Path, state: dict) -> None:
        self.path = path
        self.path.write_text(json.dumps(state), encoding="utf-8")
        self.calls: list[str] = []

    def script(self) -> str:
        return str(Path(__file__).parent / "fake_adb.py")


@pytest.fixture()
def fake_adb(tmp_path):
    def make(state: dict) -> tuple[FakeAdb, Reconnector]:
        fake = FakeAdb(tmp_path / "state.json", state)
        reconnector = Reconnector(tmp_path / "adb.exe")
        original_run = subprocess.run

        def patched(*args, **kwargs):
            fake.calls.append(" ".join(args))
            done = original_run(
                [sys.executable, fake.script(), str(fake.path), " ".join(args)],
                capture_output=True,
                text=True,
                timeout=20,
            )
            return done.returncode, (done.stdout + done.stderr).strip()

        reconnector._adb = patched
        return fake, reconnector

    return make


def test_the_configured_serial_wins(fake_adb) -> None:
    fake, r = fake_adb({"devices": ["192.168.1.8:5555"]})
    assert r.reconnect("192.168.1.8:5555") == "192.168.1.8:5555"
    assert "connect" not in " ".join(fake.calls)  # already there: no connect attempt at all


def test_mdns_finds_the_phone_after_a_reboot(fake_adb) -> None:
    # The old TCP port is gone; Wireless debugging is on a new random port.
    fake, r = fake_adb(
        {
            "devices": [],
            "connect": {"192.168.1.8:5555": False, "192.168.1.8:46841": True},
            "mdns": SERVICES_OUTPUT,
        }
    )
    assert r.reconnect("192.168.1.8:5555") == "192.168.1.8:46841"
    calls = " ".join(fake.calls)
    assert "mdns services" in calls  # it looked before giving up


def test_no_phone_and_no_cable_is_an_empty_answer(fake_adb) -> None:
    fake, r = fake_adb({"devices": [], "connect": {}, "mdns": "List of discovered mdns services\n"})
    assert r.reconnect("192.168.1.8:5555") == ""


def test_the_cable_fallback_sets_tcpip(fake_adb) -> None:
    fake, r = fake_adb(
        {
            "devices": ["0953925324001286"],  # the phone on USB, Wi-Fi adb gone (rebooted)
            "connect": {"192.168.1.8:5555": False, "192.168.1.8:5555-after-tcpip": True},
            "mdns": "List of discovered mdns services\n",
        }
    )
    # The TCP port comes back on the same address; the fake flips it on after `tcpip 5555` runs.
    calls: list[str] = []
    original = r._adb

    def patched(*args, **kwargs):
        calls.append(" ".join(args))
        code, out = original(*args)
        if "tcpip 5555" in calls[-1]:
            state = json.loads(fake.path.read_text())
            state["connect"]["192.168.1.8:5555"] = True  # the port is open again after tcpip
            fake.path.write_text(json.dumps(state), encoding="utf-8")
        return code, out

    r._adb = patched
    assert r.reconnect("192.168.1.8:5555") == "192.168.1.8:5555"
    assert any("tcpip 5555" in call for call in calls)


def test_mdns_filters_by_usb_serial(fake_adb) -> None:
    mdns_two_phones = (
        "List of discovered mdns services\n"
        "adb-RRCY1032Y6F-Wj1Car\t_adb._tcp\t192.168.1.6:5555\n"
        "adb-RRCY1032Y6F-Wj1Car\t_adb-tls-connect._tcp\t192.168.1.6:39059\n"
        "adb-0953925324001286-5g4Eab\t_adb-tls-connect._tcp\t192.168.1.52:46841\n"
    )
    fake, r = fake_adb(
        {
            "devices": [],
            "connect": {
                "192.168.1.8:5555": False,
                "192.168.1.6:39059": True,
                "192.168.1.52:46841": True,
            },
            "mdns": mdns_two_phones,
        }
    )
    assert r.reconnect("192.168.1.8:5555", usb_serial="0953925324001286") == "192.168.1.52:46841"
    assert not any("192.168.1.6:39059" in call for call in fake.calls)


def test_mdns_ignores_other_phone_when_robot_absent(fake_adb) -> None:
    mdns_samsung_only = (
        "List of discovered mdns services\n"
        "adb-RRCY1032Y6F-Wj1Car\t_adb._tcp\t192.168.1.6:5555\n"
        "adb-RRCY1032Y6F-Wj1Car\t_adb-tls-connect._tcp\t192.168.1.6:39059\n"
    )
    fake, r = fake_adb(
        {
            "devices": [],
            "connect": {"192.168.1.8:5555": False, "192.168.1.6:39059": True},
            "mdns": mdns_samsung_only,
        }
    )
    assert r.reconnect("192.168.1.8:5555", usb_serial="0953925324001286") == ""
    assert not any("192.168.1.6:39059" in call for call in fake.calls)


def test_dead_ephemeral_port_falls_back_to_same_host_5555(fake_adb) -> None:
    fake, r = fake_adb(
        {
            "devices": [],
            "connect": {"192.168.1.52:38763": False, "192.168.1.52:5555": True},
            "mdns": "List of discovered mdns services\n",
        }
    )
    assert r.reconnect("192.168.1.52:38763", usb_serial="0953925324001286") == "192.168.1.52:5555"


def test_mdns_tcp_5555_service_matches_usb_serial(fake_adb) -> None:
    mdns_tcp = (
        "List of discovered mdns services\n"
        "adb-RRCY1032Y6F-Wj1Car\t_adb._tcp\t192.168.1.6:5555\n"
        "adb-0953925324001286-5g4Eab\t_adb._tcp\t192.168.1.52:5555\n"
    )
    fake, r = fake_adb(
        {
            "devices": [],
            "connect": {
                "192.168.1.8:5555": False,
                "192.168.1.6:5555": True,
                "192.168.1.52:5555": True,
            },
            "mdns": mdns_tcp,
        }
    )
    assert r.reconnect("192.168.1.8:5555", usb_serial="0953925324001286") == "192.168.1.52:5555"
    assert not any("192.168.1.6:5555" in call for call in fake.calls)


def test_switch_transport_takes_an_online_wifi_transport_of_the_same_model(tmp_path) -> None:
    """[NFP] 2026-12-14: Wireless debugging came back on a new ip:port that no pool, cache or mDNS list held."""
    r = Reconnector(tmp_path / "adb.exe", expected_model="Infinix_X6815D")
    r.devices = lambda: {"192.168.1.6:35405": "device", "192.168.1.8:43661": "device"}
    r.devices_long = lambda: {
        "192.168.1.6:35405": {"state": "device", "model": "SM_S936B"},   # the owner's other phone: never taken
        "192.168.1.8:43661": {"state": "device", "model": "Infinix_X6815D"},
    }
    r.mdns_services = lambda: []
    found, pool = r.switch_transport("0953925324001286", pool=["192.168.1.52:34421"], budget_s=3.0)
    assert found == "192.168.1.8:43661"
    assert pool[0] == "192.168.1.8:43661"


def test_switch_transport_never_takes_another_model(tmp_path) -> None:
    r = Reconnector(tmp_path / "adb.exe", expected_model="Infinix_X6815D")
    r.devices = lambda: {"192.168.1.6:35405": "device"}
    r.devices_long = lambda: {"192.168.1.6:35405": {"state": "device", "model": "SM_S936B"}}
    r.mdns_services = lambda: []
    r.connect = lambda *a, **k: False
    r.reconnect_offline = lambda *a, **k: None
    found, _ = r.switch_transport("0953925324001286", pool=[], budget_s=2.0)
    assert found != "192.168.1.6:35405"


def test_resolve_transports_rejects_samsung_and_picks_infinix(tmp_path, monkeypatch) -> None:
    """When both SM_S936B and Infinix_X6815D appear in `adb devices -l`, never pick or cache Samsung."""
    from robotapp.cli import resolve_transports
    from robotapp.config import Settings

    infinix_tls = "adb-0953925324001286-5g4Eab._adb-tls-connect._tcp"
    samsung_wifi = "192.168.1.67:46501"
    cache_path = tmp_path / "transports.json"
    cache_path.write_text(
        json.dumps({"transports": ["192.168.1.8:5555"], "device_model": "Infinix_X6815D"}),
        encoding="utf-8",
    )

    monkeypatch.setattr(
        Reconnector,
        "devices",
        lambda self: {samsung_wifi: "device", infinix_tls: "device"},
    )
    monkeypatch.setattr(
        Reconnector,
        "devices_long",
        lambda self: {
            samsung_wifi: {"state": "device", "model": "SM_S936B"},
            infinix_tls: {"state": "device", "model": "Infinix_X6815D"},
        },
    )
    monkeypatch.setattr(
        Reconnector,
        "mdns_services",
        lambda self: parse_mdns(
            "List of discovered mdns services\n"
            f"adb-RRCY1032Y6F-Wj1Car\t_adb-tls-connect._tcp\t{samsung_wifi}\n"
            "adb-0953925324001286-5g4Eab\t_adb-tls-connect._tcp\t192.168.1.8:43661\n"
        ),
    )

    settings = Settings(adb=tmp_path / "adb.exe", serial="192.168.1.8:5555", usb_serial="", data_dir=tmp_path)
    serial, pool = resolve_transports(settings, emit_event=False)
    assert serial == infinix_tls
    assert samsung_wifi not in pool
    saved = json.loads(cache_path.read_text(encoding="utf-8"))
    assert samsung_wifi not in saved["transports"]
    assert infinix_tls in saved["transports"]
    assert saved["device_model"] == "Infinix_X6815D"

    # Even with no cached device_model and empty usb_serial, SM_* is refused.
    r_empty = Reconnector(tmp_path / "adb.exe")
    r_empty.devices_long = lambda: {
        samsung_wifi: {"state": "device", "model": "SM_S936B"},
        infinix_tls: {"state": "device", "model": "Infinix_X6815D"},
    }
    assert r_empty._matches_this_phone(samsung_wifi) == (False, "SM_S936B")
    assert r_empty._matches_this_phone(infinix_tls) == (True, "Infinix_X6815D")


def test_poisoned_samsung_cache_is_ignored_and_reconnect_refuses_samsung(tmp_path, monkeypatch) -> None:
    """Even if transports.json was poisoned with SM_S936B, resolve_transports and reconnect() never return it."""
    from robotapp.cli import resolve_transports
    from robotapp.config import Settings

    infinix_tls = "adb-0953925324001286-5g4Eab._adb-tls-connect._tcp"
    samsung_wifi = "192.168.1.67:46501"
    cache_path = tmp_path / "transports.json"
    cache_path.write_text(
        json.dumps({"transports": [samsung_wifi], "device_model": "SM_S936B"}),
        encoding="utf-8",
    )

    state = {"both": True}
    monkeypatch.setattr(
        Reconnector,
        "devices",
        lambda self: ({samsung_wifi: "device", infinix_tls: "device"} if state["both"] else {samsung_wifi: "device"}),
    )
    monkeypatch.setattr(
        Reconnector,
        "devices_long",
        lambda self: (
            {
                samsung_wifi: {"state": "device", "model": "SM_S936B"},
                infinix_tls: {"state": "device", "model": "Infinix_X6815D"},
            }
            if state["both"]
            else {samsung_wifi: {"state": "device", "model": "SM_S936B"}}
        ),
    )
    monkeypatch.setattr(
        Reconnector,
        "mdns_services",
        lambda self: parse_mdns(
            "List of discovered mdns services\n"
            f"adb-RRCY1032Y6F-Wj1Car\t_adb-tls-connect._tcp\t{samsung_wifi}\n"
            "adb-0953925324001286-5g4Eab\t_adb-tls-connect._tcp\t192.168.1.8:43661\n"
        ),
    )

    settings = Settings(adb=tmp_path / "adb.exe", serial="192.168.1.8:5555", usb_serial="", data_dir=tmp_path)
    serial, pool = resolve_transports(settings, emit_event=False)
    assert serial == infinix_tls
    assert samsung_wifi not in pool
    saved = json.loads(cache_path.read_text(encoding="utf-8"))
    assert saved["device_model"] == "Infinix_X6815D"

    # When Infinix is absent and only Samsung is reachable via mDNS, reconnect() returns "" cleanly.
    state["both"] = False
    r_only_sam = Reconnector(tmp_path / "adb.exe", cache_path=cache_path)
    r_only_sam.connect = lambda *a, **k: False
    r_only_sam.ensure_server = lambda: None
    assert r_only_sam.reconnect("192.168.1.8:5555", cable_fallback=False, usb_serial="") == ""


@pytest.mark.parametrize("expected_model", ["Infinix_X6815D", ""])
def test_switch_transport_refuses_samsung_mdns_when_usb_serial_empty(tmp_path, expected_model) -> None:
    """Reproduces 2026-12-15 r2_ig: dropped Infinix Wi-Fi must never jump to Samsung on mDNS."""
    samsung_wifi = "192.168.1.67:46501"
    connect_calls: list[str] = []
    disconnected: list[str] = []

    r = Reconnector(tmp_path / "adb.exe", expected_model=expected_model)
    r.devices = lambda: {samsung_wifi: "device"}
    r.devices_long = lambda: {samsung_wifi: {"state": "device", "model": "SM_S936B"}}
    r.mdns_services = lambda: parse_mdns(
        "List of discovered mdns services\n"
        f"adb-RRCY1032Y6F-Wj1Car\t_adb-tls-connect._tcp\t{samsung_wifi}\n"
    )
    r.connect = lambda s, **k: connect_calls.append(s) or False
    r.disconnect = lambda s: disconnected.append(s)

    found, pool = r.switch_transport(
        "192.168.1.52:36065",
        configured_serial="",
        usb_serial="",
        pool=["192.168.1.52:36065"],
        budget_s=2.0,
        cable_fallback=False,
    )
    assert found == ""
    assert not any(c.startswith("192.168.1.67:") for c in connect_calls)
    assert samsung_wifi not in pool
    assert "192.168.1.67:5555" not in pool

    # Known Samsung mDNS (`RRCY1032Y6F` / `192.168.1.67`) must be refused BEFORE `adb connect` runs,
    # AND an unknown foreign Samsung on a different IP (`192.168.1.99:46501`) that connects must be disconnected.
    foreign_wifi = "192.168.1.99:46501"
    connected: set[str] = set()
    connect_attempts: list[str] = []
    r2 = Reconnector(tmp_path / "adb.exe", expected_model=expected_model)
    r2.devices = lambda: {s: "device" for s in connected}
    r2.devices_long = lambda: {s: {"state": "device", "model": "SM_S936B"} for s in connected}
    r2.mdns_services = lambda: parse_mdns(
        "List of discovered mdns services\n"
        f"adb-RRCY1032Y6F-Wj1Car\t_adb-tls-connect._tcp\t{samsung_wifi}\n"
        f"adb-FOREIGN12345-AbCdEf\t_adb-tls-connect._tcp\t{foreign_wifi}\n"
    )

    def fake_connect(s, **k):
        connect_attempts.append(s)
        if s in (samsung_wifi, foreign_wifi):
            connected.add(s)
            return True
        return False

    r2.connect = fake_connect
    r2.disconnect = lambda s: (connected.discard(s), disconnected.append(s))

    found2, pool2 = r2.switch_transport(
        "192.168.1.52:36065",
        configured_serial="",
        usb_serial="",
        pool=["192.168.1.52:36065"],
        budget_s=2.0,
        cable_fallback=False,
    )
    assert found2 == ""
    assert not any(c.startswith("192.168.1.67:") for c in connect_attempts)
    assert samsung_wifi not in connected
    assert samsung_wifi not in pool2
    assert foreign_wifi in disconnected
    assert foreign_wifi not in connected
    assert foreign_wifi not in pool2


def test_forbidden_model_variants_and_poisoned_cache_drops_transports(tmp_path) -> None:
    from robotapp.reconnect import _is_forbidden_model, load_transport_cache, save_transport_cache

    assert _is_forbidden_model("SM_S936B") is True
    assert _is_forbidden_model("sm-s936b") is True
    assert _is_forbidden_model("Samsung Galaxy S25") is True
    assert _is_forbidden_model("Infinix_X6815D") is False
    assert _is_forbidden_model("") is False

    cache = tmp_path / "transports.json"
    cache.write_text(
        json.dumps({"transports": ["192.168.1.67:46501"], "device_model": "SM-S936B"}),
        encoding="utf-8",
    )
    assert load_transport_cache(cache) == ([], "")
    save_transport_cache(cache, ["192.168.1.8:5555"], device_model="Infinix_X6815D")
    saved = json.loads(cache.read_text(encoding="utf-8"))
    assert saved == {"transports": ["192.168.1.8:5555"], "device_model": "Infinix_X6815D"}


def test_remember_refuses_forbidden_model_without_model_map(tmp_path) -> None:
    from robotapp.reconnect import Reconnector, load_transport_cache

    cache = tmp_path / "transports.json"
    r = Reconnector(tmp_path / "adb.exe", cache_path=cache)
    r.devices_long = lambda: {}
    r.remember(["192.168.1.67:46501"], device_model="SM_S936B")
    assert load_transport_cache(cache) == ([], "")


def test_tcpip_from_cable_refuses_samsung_and_picks_robot_usb(tmp_path) -> None:
    calls: list[tuple[str, ...]] = []
    r = Reconnector(tmp_path / "adb.exe", expected_model="Infinix_X6815D")
    r.devices = lambda: {"SAMSUNG_USB": "device", "ROBOT_USB": "device"}
    r.devices_long = lambda: {
        "SAMSUNG_USB": {"state": "device", "model": "SM_S936B"},
        "ROBOT_USB": {"state": "device", "model": "Infinix_X6815D"},
    }
    r._adb = lambda *args, **kwargs: calls.append(args) or (0, "")
    assert r.tcpip_from_cable("192.168.1.52:5555") is True
    assert calls == [("-s", "ROBOT_USB", "tcpip", "5555")]

    calls.clear()
    r.devices = lambda: {"SAMSUNG_USB": "device"}
    r.devices_long = lambda: {"SAMSUNG_USB": {"state": "device", "model": "SM_S936B"}}
    assert r.tcpip_from_cable("192.168.1.67:5555") is False
    assert calls == []


def test_reconnect_refuses_pinned_usb_transport_with_wrong_model(tmp_path) -> None:
    r = Reconnector(tmp_path / "adb.exe", expected_model="Infinix_X6815D")
    r.devices = lambda: {"ROBOT_USB": "device"}
    r.devices_long = lambda: {"ROBOT_USB": {"state": "device", "model": "SM_S936B"}}
    r.find_phone = lambda *args, **kwargs: []
    assert r.reconnect("192.168.1.8:5555", cable_fallback=False, usb_serial="ROBOT_USB") == ""

    r.devices_long = lambda: {"ROBOT_USB": {"state": "device", "model": "Infinix_X6815D"}}
    assert r.reconnect("192.168.1.8:5555", cable_fallback=False, usb_serial="ROBOT_USB") == "ROBOT_USB"


def test_adb_phone_relink_passes_expected_model_and_refuses_wrong_device(tmp_path, monkeypatch) -> None:
    from robotapp.adb import AdbPhone

    samsung_wifi = "192.168.1.67:46501"
    monkeypatch.setattr(Reconnector, "devices", lambda self: {samsung_wifi: "device"})
    monkeypatch.setattr(Reconnector, "devices_long", lambda self: {samsung_wifi: {"state": "device", "model": "SM_S936B"}})
    monkeypatch.setattr(
        Reconnector,
        "mdns_services",
        lambda self: parse_mdns(
            "List of discovered mdns services\n"
            f"adb-RRCY1032Y6F-Wj1Car\t_adb-tls-connect._tcp\t{samsung_wifi}\n"
        ),
    )
    monkeypatch.setattr(Reconnector, "connect", lambda self, *a, **k: False)
    monkeypatch.setattr(Reconnector, "disconnect", lambda self, *a, **k: None)

    seen_models: list[str] = []
    orig_switch = Reconnector.switch_transport

    def spy_switch(self, *args, **kwargs):
        seen_models.append(self.expected_model)
        return orig_switch(self, *args, **kwargs)

    monkeypatch.setattr(Reconnector, "switch_transport", spy_switch)

    phone = AdbPhone(
        tmp_path / "adb.exe",
        "192.168.1.52:36065",
        usb_serial="",
        expected_model="Infinix_X6815D",
        transport_cache=tmp_path / "transports.json",
    )
    phone.guard = type("G", (), {"check": lambda *a, **k: None})()
    monkeypatch.setattr(phone, "close", lambda: None)

    assert phone._relink(wait_s=2.0) is False
    assert seen_models == ["Infinix_X6815D"]
    assert phone.serial == "192.168.1.52:36065"
    assert samsung_wifi not in phone.transports


@pytest.mark.parametrize("expected_model", ["", "Infinix_X6815D"])
@pytest.mark.parametrize(
    "meta",
    [None, {"state": "device"}, {"state": "device", "model": ""}, {"state": "device", "model": "Pixel_8"}],
)
def test_missing_or_unknown_model_metadata_fails_closed_everywhere(tmp_path, expected_model, meta) -> None:
    """No legacy-mock pass and no devices -l bypass for missing/unknown model metadata."""
    usb = "0953925324001286"
    wifi = "192.168.1.8:43661"
    cache = tmp_path / "transports.json"
    r = Reconnector(
        tmp_path / "adb.exe",
        expected_model=expected_model,
        cache_path=cache,
    )
    long_map = {} if meta is None else {usb: dict(meta), wifi: dict(meta)}
    r.devices = lambda: {usb: "device", wifi: "device"}
    r.devices_long = lambda: long_map
    adb_calls: list[tuple[str, ...]] = []
    r._adb = lambda *args, **kwargs: adb_calls.append(args) or (0, "")

    assert r._matches_this_phone(usb)[0] is False
    assert r._matches_this_phone(usb, usb_serial=usb)[0] is False
    assert r._matches_this_phone(wifi, usb_serial=usb)[0] is False
    assert r.tcpip_from_cable("192.168.1.52:5555") is False
    assert r.tcpip_from_cable("192.168.1.52:5555", usb_serial=usb) is False
    assert not any("tcpip" in call for call in adb_calls)
    r.find_phone = lambda *a, **k: []
    assert r.reconnect("192.168.1.52:5555", cable_fallback=False, usb_serial=usb) == ""

    r.mdns_services = lambda: parse_mdns(
        "List of discovered mdns services\n"
        f"adb-0953925324001286-5g4Eab\t_adb-tls-connect._tcp\t{wifi}\n"
    )
    r.connect = lambda *a, **k: False
    r.disconnect = lambda *a, **k: None
    r.reconnect_offline = lambda *a, **k: None
    r.ensure_server = lambda: None
    assert wifi not in r.discover_transports(wifi)
    assert r.find_phone(wifi, usb_serial=usb) == []
    found, pool = r.switch_transport(
        "192.168.1.52:36065",
        configured_serial="",
        usb_serial=usb,
        pool=["192.168.1.52:36065"],
        budget_s=2.0,
        cable_fallback=False,
    )
    assert found == ""
    assert wifi not in pool

    r.remember([wifi], device_model="Infinix_X6815D")
    assert not cache.exists()


@pytest.mark.parametrize("expected_model", ["", "Infinix_X6815D"])
def test_identified_infinix_recovers_without_cache(tmp_path, expected_model) -> None:
    """An identified Infinix X6815D is still accepted when no model is pinned or cached."""
    usb = "0953925324001286"
    new_wifi = "192.168.1.9:43210"
    calls: list[tuple[str, ...]] = []
    r = Reconnector(tmp_path / "adb.exe", expected_model=expected_model)
    r.devices = lambda: {usb: "device", new_wifi: "device"}
    r.devices_long = lambda: {
        usb: {"state": "device", "model": "Infinix_X6815D"},
        new_wifi: {"state": "device", "model": "infinix_x6815d"},
    }
    r._adb = lambda *args, **kwargs: calls.append(args) or (0, "")
    r.find_phone = lambda *args, **kwargs: []
    r.mdns_services = lambda: []

    assert r._matches_this_phone(usb)[0] is True
    assert r.reconnect("192.168.1.52:5555", cable_fallback=False, usb_serial=usb) == usb
    assert r.tcpip_from_cable("192.168.1.52:5555", usb_serial=usb) is True
    assert calls == [("-s", usb, "tcpip", "5555")]
    found, pool = r.switch_transport(
        "192.168.1.52:36065",
        pool=[],
        budget_s=2.0,
        cable_fallback=False,
    )
    assert found == new_wifi
    assert pool[0] == new_wifi


@pytest.mark.parametrize(
    "candidate_meta",
    [
        None,
        {"state": "device"},
        {"state": "device", "model": ""},
        {"state": "device", "model": "Pixel_8"},
        {"state": "device", "model": "SM_S936B"},
    ],
)
def test_reconnect_cable_candidate_must_be_verified_else_disconnected(tmp_path, candidate_meta) -> None:
    cand = "192.168.1.52:5555"
    connected = {"flag": False}
    disconnected: list[str] = []
    r = Reconnector(tmp_path / "adb.exe")
    r.devices = lambda: ({cand: "device"} if connected["flag"] else {})
    r.devices_long = lambda: (
        {cand: dict(candidate_meta)} if connected["flag"] and candidate_meta is not None else {}
    )
    r.tcpip_from_cable = lambda *a, **k: True
    r.mdns_candidates = lambda **k: []
    r.ensure_server = lambda: None
    r.connect = lambda s, **k: (connected.__setitem__("flag", True) or True) if s == cand else False

    def _disconnect(serial: str) -> None:
        disconnected.append(serial)
        if serial == cand:
            connected["flag"] = False

    r.disconnect = _disconnect
    assert r.reconnect(cand, cable_fallback=True, usb_serial="") == ""
    assert cand in disconnected


def test_lan_scan_refuses_connected_device_with_missing_model_metadata(tmp_path) -> None:
    candidate = "192.168.1.8:5555"
    connected = {"flag": False}
    disconnected: list[str] = []
    r = Reconnector(tmp_path / "adb.exe", lan_scan=True)
    r.mdns_services = lambda: []
    r.devices_long = lambda: {candidate: {"state": "device"}} if connected["flag"] else {}

    def _connect(serial: str, **kwargs) -> bool:
        if serial != candidate:
            return False
        connected["flag"] = True
        return True

    def _disconnect(serial: str) -> None:
        disconnected.append(serial)
        if serial == candidate:
            connected["flag"] = False

    r.connect = _connect
    r.disconnect = _disconnect
    found = r.find_on_lan_5555(
        "192.168.1.52:5555",
        usb_serial="0953925324001286",
        arp_hosts_fn=lambda prefix: ["192.168.1.8"],
        probe_fn=lambda ips, timeout=0.35: [candidate],
    )
    assert found == []
    assert disconnected == [candidate]


def test_remember_persists_only_verified_infinix_transports(tmp_path) -> None:
    from robotapp.reconnect import load_transport_cache

    cache = tmp_path / "transports.json"
    good = "192.168.1.8:5555"
    unverified = "192.168.1.9:5555"
    samsung = "192.168.1.67:46501"
    unknown = "192.168.1.10:5555"
    r = Reconnector(tmp_path / "adb.exe", cache_path=cache)
    r.devices_long = lambda: {
        good: {"state": "device", "model": "Infinix_X6815D"},
        unverified: {"state": "device"},
        samsung: {"state": "device", "model": "SM_S936B"},
        unknown: {"state": "device", "model": "Pixel_8"},
    }
    r.remember([samsung, unverified, unknown, good], device_model="Infinix_X6815D")
    assert load_transport_cache(cache) == ([good], "Infinix_X6815D")
    assert json.loads(cache.read_text(encoding="utf-8"))["transports"] == [good]

    cache2 = tmp_path / "transports2.json"
    r2 = Reconnector(tmp_path / "adb.exe", cache_path=cache2)
    r2.devices_long = lambda: {}
    r2.remember([good], device_model="Infinix_X6815D")
    assert not cache2.exists()


def test_fake_adb_fixture_reports_model_and_missing_model_fails_closed(fake_adb) -> None:
    fake, r = fake_adb({"devices": ["0953925324001286"]})
    meta = r.devices_long()["0953925324001286"]
    assert meta["state"] == "device"
    assert meta["model"] == "Infinix_X6815D"
    assert r.reconnect("192.168.1.8:5555", cable_fallback=False, usb_serial="0953925324001286") == "0953925324001286"

    fake2, r2 = fake_adb(
        {
            "devices": ["0953925324001286"],
            "models": {"0953925324001286": "", "192.168.1.8:5555": ""},
            "connect": {"192.168.1.8:5555": True},
            "mdns": "List of discovered mdns services\n",
        }
    )
    assert "model" not in r2.devices_long()["0953925324001286"]
    assert r2.tcpip_from_cable("192.168.1.8:5555") is False
    assert r2.reconnect("192.168.1.8:5555", usb_serial="0953925324001286") == ""
    assert not any("tcpip" in call for call in fake2.calls)
    assert r2.state_of("192.168.1.8:5555") == ""

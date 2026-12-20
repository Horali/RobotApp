"""Offline replay of the User 11 Infinix Android 13 VPN and warmup paths."""

from __future__ import annotations

import json
from datetime import datetime
from types import SimpleNamespace

import pytest

from robotapp import cli, vpn, warmup
from robotapp.config import Settings
from robotapp.errors import NeedsHuman, RobotError
from robotapp.ui import Element
from robotapp.warmup import first_post
from robotapp.warmup.base import SessionCutoff, WarmupSessionDriver, WarmupSpec
from robotapp.window import WIB

SFA = vpn.SFA_PACKAGE
YOUTUBE = "com.google.android.youtube"
UID_LIST = "package:io.nekohasekai.sfa uid:1110238"
UID_PS = "UID ARGS\n1110238 io.nekohasekai.sfa"
USER_PS = "USER ARGS\nu11_a238     io.nekohasekai.sfa"
SERVICES = """ACTIVITY MANAGER SERVICES (dumpsys activity services)
  User 10 active services:
  * ServiceRecord{42a2a70 u10 io.nekohasekai.sfa/.bg.VPNService}
    app=ProcessRecord{22a20 12910:io.nekohasekai.sfa/u10a238}
    isForeground=true
  User 11 active services:
  * ServiceRecord{142aa76 u11 io.nekohasekai.sfa/.bg.VPNService}
    app=ProcessRecord{1242aa 12911:io.nekohasekai.sfa/u11a238}
    isForeground=true
"""
PROVIDERS = "84: VpnNetworkProvider:11\n4: VpnNetworkProvider:0"
OTHER_VPN = "NetworkAgentInfo{network{212} ni{VPN CONNECTED} Uids: <{1000000-1099999}> OwnerUid: 1010238}"
USER11_VPN = (
    "NetworkAgentInfo{network{213} ni{VPN CONNECTED extra: } InterfaceName: tun0 "
    "Uids: <{1100000-1199999}> OwnerUid: 1110238 AdminUids: [1110238]}"
)
EXIT_INFO = "pid=12911 reason=11 (USER STOPPED) description=stop user 11 due to finish user"


class Clock:
    now = 0.0

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


class RecordedPhone:
    def __init__(self, clock: Clock | None = None) -> None:
        self.clock = clock or Clock()
        self.connects_at = 0.0
        self.numeric_ps = UID_PS
        self.named_ps = USER_PS
        self.services = SERVICES
        self.connectivity = USER11_VPN
        self.bucket = "5"
        self.user = 11
        self.front = (YOUTUBE, self.user)
        self.refocus = True
        self.calls: list[tuple] = []

    def shell(self, command: str, timeout: float = 20) -> str:
        self.calls.append(("shell", command))
        assert timeout > 0
        if "dumpsys connectivity" in command:
            return self.connectivity if self.clock() >= self.connects_at else PROVIDERS
        if "get secure always_on_vpn_app" in command:
            return SFA
        if "get secure always_on_vpn_lockdown" in command:
            return "1"
        if command.startswith("pm list packages -U --user 11"):
            return UID_LIST
        if command == "ps -A -o UID,ARGS":
            return self.numeric_ps
        if command == "ps -A -o USER,ARGS":
            return self.named_ps
        if command == f"dumpsys activity services {SFA}":
            return self.services
        if command == f"dumpsys activity exit-info {SFA}":
            return EXIT_INFO
        if command == "am get-current-user":
            return str(self.user)
        if command.startswith("am get-standby-bucket"):
            return self.bucket
        if "/proc/meminfo" in command:
            return "MemTotal: 7938048 kB\nMemAvailable: 3891200 kB\nSwapTotal: 3145724 kB\nSwapFree: 2621440 kB\n"
        if "/proc/loadavg" in command:
            return "1.20 1.10 1.00 1/500 1234\n"
        if "dumpsys battery" in command:
            return "level: 85\ntemperature: 350\nstatus: 2\n"
        return ""

    def battery(self):
        from robotapp.adb import Battery
        return Battery(85, 35.0, "2")

    def settings_get(self, namespace: str, key: str, user: int) -> str:
        return self.shell(f"settings --user {user} get {namespace} {key}")

    def current_user(self) -> int:
        return self.user

    def fore_app(self) -> tuple[str, int]:
        return self.front

    def start_app(self, package: str, user: int) -> None:
        self.calls.append(("start", package, user))
        if package == SFA or self.refocus:
            self.front = (package, user)

    def force_stop(self, package: str, user: int) -> None:
        self.calls.append(("force_stop", package, user))


@pytest.mark.parametrize("sample", [
    UID_PS,
    USER_PS,
    "UID ARGS\n1110238 io.nekohasekai.sfa:bg",
    "USER ARGS\nu11_a238 io.nekohasekai.sfa:bg --flag",
])
def test_process_parser_accepts_exact_processes_in_user11(sample):
    assert vpn._parse_sfa_alive(sample, 11, uid=1110238) is True
    assert vpn._parse_sfa_alive(sample, 10, uid=1010238) is False


@pytest.mark.parametrize("sample", [
    "UID ARGS\n1110239 io.nekohasekai.sfa",
    "USER ARGS\nu1_a238 io.nekohasekai.sfa",
    "USER ARGS\nu111_a238 io.nekohasekai.sfa",
    "UID ARGS\n1110238 io.nekohasekai.sfa.other",
    "UID ARGS\n1110238 another.app io.nekohasekai.sfa",
])
def test_process_parser_rejects_similar_names_and_other_uids(sample):
    assert vpn._parse_sfa_alive(sample, 11, uid=1110238) is False


@pytest.mark.parametrize("sample", ["", "UID ARGS", "UID ARGS\n1110238 io.nekohasekai.sf", "bad ps option"])
def test_service_confirms_single_missing_or_truncated_process_read(sample):
    phone = RecordedPhone()
    phone.numeric_ps = sample
    phone.named_ps = ""
    assert vpn.sfa_service_state(phone, 11) == {"present": True, "pid": 12911, "foreground": True}
    assert vpn.sfa_service_state(phone, 10)["pid"] == 12910
    assert vpn.sfa_alive(phone, 11) is True
    assert vpn.vpn_state(phone, 11)["up"] is True


def test_stale_connection_cannot_mask_a_dead_or_unverified_service():
    phone = RecordedPhone()
    phone.numeric_ps = "UID ARGS\n1010238 io.nekohasekai.sfa"
    phone.named_ps = "USER ARGS\nu10_a238 io.nekohasekai.sfa"
    phone.services = SERVICES.split("  User 11")[0]
    assert vpn.vpn_state(phone, 11)["sfa_alive"] is False
    assert vpn.vpn_state(phone, 11)["up"] is False
    phone.numeric_ps = phone.named_ps = phone.services = ""
    assert vpn.vpn_state(phone, 11)["sfa_alive"] is None
    assert vpn.vpn_state(phone, 11)["up"] is False


def test_connectivity_requires_user_ownership_and_a_real_connection():
    phone = RecordedPhone()
    phone.connectivity = f"{PROVIDERS}\n{OTHER_VPN}"
    assert vpn._vpn_lines_for_user(phone.connectivity, 10) == [OTHER_VPN]
    assert vpn.vpn_state(phone, 11)["up"] is False
    phone.connectivity += f"\n{USER11_VPN}"
    assert vpn._vpn_lines_for_user(phone.connectivity, 11) == [USER11_VPN]
    assert vpn.vpn_state(phone, 11)["up"] is True
    phone.connectivity = USER11_VPN.replace("OwnerUid: 1110238", "OwnerUid: 1110999")
    assert vpn.vpn_state(phone, 11)["up"] is False
    phone.connectivity = "TRANSPORT_VPN Uids: <{1110000-1119999}>"
    assert vpn.vpn_state(phone, 11)["up"] is True
    phone.connectivity += " OwnerUid: 1010238"
    assert vpn.vpn_state(phone, 11)["up"] is False
    for connectivity in (PROVIDERS, "NetworkAgentInfo{ni{VPN CONNECTED}}",
                         "TRANSPORT_VPN VPN DISCONNECTED OwnerUid: 1110238"):
        phone.connectivity = connectivity
        assert vpn.vpn_state(phone, 11)["up"] is False


@pytest.mark.parametrize(("bucket", "promoted"), [("5", False), ("10", False), ("45", True), ("unknown 45", False)])
def test_standby_only_promotes_an_inactive_numeric_bucket(bucket, promoted):
    phone = RecordedPhone()
    phone.bucket = bucket
    assert vpn.ensure_standby_active(phone, 11) == ([SFA] if promoted else [])
    expected = [("shell", f"am get-standby-bucket --user 11 {SFA}")]
    if promoted:
        expected.append(("shell", f"am set-standby-bucket --user 11 {SFA} active"))
    assert phone.calls == expected


def _recover(phone, screen, events):
    def no_rebuild():
        pytest.fail("in-run recovery tried to rebuild the VPN")

    return cli.ensure_vpn(phone, screen, None, None, 11, "stored", events.append, rebuild=no_rebuild,
                          in_run=True, clock=phone.clock, sleep=phone.clock.sleep)


def test_always_on_recovers_during_grace_without_opening_sfa():
    phone = RecordedPhone()
    phone.connects_at = 2.0
    assert _recover(phone, None, [])
    assert phone.clock() == 2.0
    assert all(call[0] != "start" for call in phone.calls)


@pytest.mark.parametrize("connects_at", [0.0, 3.0])
def test_in_run_recovery_does_not_open_sfa_if_user11_lost_the_foreground(connects_at):
    phone = RecordedPhone()
    phone.user = 10
    phone.connects_at = connects_at
    events = []
    assert not _recover(phone, None, events)
    assert all(call[0] != "start" for call in phone.calls)
    assert events[-1]["phase"] == "user_not_in_foreground"
    assert events[-1]["snapshot"]["current_user"] == 10


def test_warmup_startup_rejects_up_vpn_without_lockdown():
    phone = RecordedPhone()
    phone.settings_get = lambda _namespace, key, _user: SFA if key == "always_on_vpn_app" else "0"
    assert not cli.ensure_vpn(phone, None, None, None, 11, "", lambda _event: None, require_lockdown=True)


def test_resolve_transports_refuses_rejected_configured_address(tmp_path, monkeypatch):
    from robotapp.reconnect import Reconnector

    settings = Settings(serial="192.168.1.8:5555", usb_serial="", data_dir=tmp_path)
    monkeypatch.setattr(Reconnector, "discover_transports", lambda *_a, **_kw: [])
    monkeypatch.setattr(Reconnector, "devices", lambda _self: {settings.serial: "device"})
    monkeypatch.setattr(Reconnector, "devices_long", lambda _self: {
        settings.serial: {"state": "device", "model": "SM_S936B"},
    })
    monkeypatch.setattr(Reconnector, "reconnect", lambda *_a, **_kw: "")
    with pytest.raises(RobotError, match="no verified robot phone transport"):
        cli.resolve_transports(settings)


def _spec_body(**overrides):
    return {"proto": 1, "job_id": "user11-test", "brand": "vtubers", "profile_id": "profile",
            "platform": "youtube", "user": 11, "proxy_id": "stored", **overrides}


def _driver(phone, screen=None, recovery=None, **kwargs):
    driver = WarmupSessionDriver(
        WarmupSpec.from_json(_spec_body()), phone, screen, lambda _event: None, ensure_vpn=recovery,
        clock=phone.clock, sleep=phone.clock.sleep, wall_clock=lambda: datetime(2026, 12, 15, 1, tzinfo=WIB), **kwargs,
    )
    driver.app_package = YOUTUBE
    return driver


@pytest.mark.parametrize("refocus", [True, False])
def test_failed_guard_uses_stored_profile_then_collapses_shade_and_verifies_focus(refocus):
    phone = RecordedPhone()
    phone.connects_at = float("inf")
    phone.refocus = refocus

    def tap(button):
        phone.calls.append(("tap", button.text))
        phone.connects_at = phone.clock()

    screen = SimpleNamespace(elements=lambda: [Element(text="Start")], tap=tap)
    driver = _driver(phone, screen, lambda: _recover(phone, screen, []))
    phone.clock.sleep(4.9)
    driver.check_environment()
    assert not phone.calls
    phone.clock.sleep(0.1)
    if refocus:
        driver.check_environment()
        assert phone.fore_app() == (YOUTUBE, 11)
    else:
        with pytest.raises(SessionCutoff) as stop:
            driver.check_environment()
        assert stop.value.reason_code == "vpn_resume_failed"
        assert phone.clock() == 15.0
    actions = [c for c in phone.calls if c[0] != "shell" or c[1] == "cmd statusbar collapse"]
    assert actions == [("start", SFA, 11), ("tap", "Start"), ("shell", "cmd statusbar collapse"),
                       ("start", YOUTUBE, 11)]


def test_in_run_deadline_reports_diagnostics_and_preserves_lockdown_and_data(monkeypatch):
    phone = RecordedPhone()
    phone.connects_at = float("inf")
    events = []
    monkeypatch.setattr(vpn, "reset_sfa", lambda *_a: pytest.fail("SFA was reset"))
    driver = _driver(phone, recovery=lambda: _recover(phone, None, events))
    phone.clock.sleep(5.0)
    with pytest.raises(SessionCutoff) as stop:
        driver.check_environment()
    assert stop.value.reason_code == "vpn_dropped"
    failure = events[-1]
    assert failure["name"] == "vpn recovery failed"
    assert failure["elapsed_s"] == 10.0
    assert failure["snapshot"] == {
        "current_user": 11, "service": {"present": True, "pid": 12911, "foreground": True},
        "exit_info": EXIT_INFO, "connectivity": PROVIDERS,
    }
    assert phone.clock() == 15.0
    assert ("start", SFA, 11) in phone.calls
    assert not any(c[0] == "force_stop" or ("shell" == c[0] and any(
        s in c[1] for s in ("pm clear", "settings put", "import-remote-profile"))) for c in phone.calls)


def test_watch_stats_add_niche_watch_seconds_for_closed_and_open_items():
    driver = _driver(RecordedPhone())
    assert driver.niche_watch_share() == 0.0
    assert driver.watch_stats()["niche_watch_share"] is None
    driver.begin_item("niche", est_len_s=5)["watched_s"] = 10.0
    driver.begin_item("off", mode="quick_skip")["watched_s"] = 5.0
    driver.begin_item("unknown")["watched_s"] = 6.0
    driver.begin_item("niche")["watched_s"] = 4.0
    assert driver.niche_watch_share() == 14 / 25
    result = driver.build_result()
    stats = result.as_event()["watch_stats"]
    assert stats["niche_watch_s"] == 14.0
    assert stats["total_watch_s"] == 25.0
    assert stats["niche_watch_share"] == 0.56
    assert (stats["items"], stats["niche_full"], stats["off_quick_skips"], stats["unknown"]) == (4, 1, 1, 1)


@pytest.mark.parametrize("sample_mode", ["default", "nightly", "first_post", "empty", "cutoff", "human", "test_mode", "partial"])
def test_cmd_warmup_emits_nightly_feed_niche_without_second_scroll(tmp_path, monkeypatch, sample_mode):
    phone = RecordedPhone()
    events = []
    vpn_calls = []
    feed_calls = []
    feed = [{"text": "@kureijiollie hololive surprise"}, {"text": "@chef pasta recipe"}, {"text": "@dog cute pets"}]
    feed = [] if sample_mode == "empty" else feed

    def read_feed(_worker):
        feed_calls.append(True)
        if sample_mode == "cutoff":
            raise SessionCutoff("window_cutoff")
        if sample_mode == "human":
            raise NeedsHuman("checkpoint")
        return feed

    class Worker:
        package = YOUTUBE

        def __init__(self, driver, *, journal):
            self.driver = driver

        def run(self):
            assert self.driver.ensure_vpn()
            return self.driver.build_result("partial" if sample_mode == "partial" else "done")

    monkeypatch.setattr(warmup, "YouTubeWarmup", Worker)
    monkeypatch.setattr(first_post, "PhoneGateReader", lambda worker: SimpleNamespace(feed=lambda: read_feed(worker)))
    monkeypatch.setattr(first_post, "collect", lambda worker, _likes: {"feed": {"value": read_feed(worker)}})
    for name in ("_wake_screen", "enter_space", "restore_stock_ime", "_cleanup_space"):
        monkeypatch.setattr(cli, name, lambda *_args, **_kwargs: None)
    monkeypatch.setattr(cli.timezone, "to_us", lambda *_args: None)
    monkeypatch.setattr(cli, "build", lambda *_args, **_kwargs: (phone, None))
    monkeypatch.setattr(cli, "screen_for", lambda *_args: SimpleNamespace())
    monkeypatch.setattr(cli, "ensure_vpn", lambda *_args, **kwargs: vpn_calls.append(kwargs) or True)
    monkeypatch.setattr(cli, "build_mode", lambda: False)
    monkeypatch.setattr(cli, "emit", events.append)
    body = _spec_body(test_mode=sample_mode == "test_mode")
    if sample_mode == "first_post":
        body["first_post_checks"] = {"expected_likes": []}
    spec = tmp_path / "spec.json"
    spec.write_text(json.dumps(body), encoding="utf-8")

    assert cli.cmd_warmup(SimpleNamespace(file=spec, sample_feed_niche=sample_mode not in ("default", "first_post")),
                          Settings(data_dir=tmp_path)) == cli.EXIT_OK
    assert vpn_calls == [{"wait_s": 25.0, "require_lockdown": True}, {"in_run": True}]
    assert ("shell", f"am get-standby-bucket --user 11 {SFA}") in phone.calls
    assert ("shell", f"dumpsys deviceidle whitelist +{SFA}") in phone.calls
    assert len(feed_calls) == (0 if sample_mode in ("default", "test_mode", "partial") else 1)
    feed_events = [event for event in events if event["t"] == "feed_niche"]
    done = next(event for event in events if event["t"] == "warmup_done")
    if sample_mode in ("nightly", "first_post", "empty"):
        stats = {"hits": 1, "total": 3, "pct": 33.3} if feed else {"hits": 0, "total": 0, "pct": None}
        assert done["feed_niche"] == stats
        assert feed_events == [{"t": "feed_niche", "app": "youtube", "profile_id": "profile", **stats}]
    else:
        assert not feed_events
        assert done["feed_niche"] is None
        assert done["outcome"] == ("partial" if sample_mode == "partial" else "done")


def test_start_recovery_app_resolves_and_caches_component_for_adb_phone():
    from robotapp.adb import AdbPhone

    phone = object.__new__(AdbPhone)
    phone._component_cache = {}
    commands: list[tuple[str, float]] = []

    def fake_shell(command: str, timeout: float = 20) -> str:
        commands.append((command, timeout))
        if command.startswith("cmd package resolve-activity"):
            return "priority=0 preferredOrder=0 match=0x108000\nio.nekohasekai.sfa/.compose.MainActivity\n"
        return "Starting: Intent { cmp=io.nekohasekai.sfa/.compose.MainActivity }"

    phone.shell = fake_shell
    vpn.start_recovery_app(phone, SFA, 11, 2.0)
    assert phone._component_cache[(11, SFA)] == "io.nekohasekai.sfa/.compose.MainActivity"
    assert commands[0][0] == f"cmd package resolve-activity --brief --user 11 {SFA}"
    assert commands[1][0] == "am start -W --user 11 -n 'io.nekohasekai.sfa/.compose.MainActivity'"

    # Subsequent recovery launch uses the cached component directly without re-resolving.
    commands.clear()
    vpn.start_recovery_app(phone, SFA, 11, 2.0)
    assert commands == [("am start -W --user 11 -n 'io.nekohasekai.sfa/.compose.MainActivity'", 2.0)]


def test_tap_start_if_present_uses_screen_and_guards_empty_xml(monkeypatch):
    import time
    from robotapp.adb import AdbPhone

    phone = object.__new__(AdbPhone)
    tapped: list[str] = []

    def fake_shell(command: str, timeout: float = 20) -> str:
        tapped.append(command)
        return ""

    phone.shell = fake_shell
    monkeypatch.setattr(vpn, "recovery_foreground", lambda *_a: (SFA, 11))

    # Observed live Infinix SFA node: clickable=False, enabled=True, desc='Start' at (912, 1932, 984, 2004).
    screen = SimpleNamespace(
        elements=lambda: [Element(desc="Start", bounds=(912, 1932, 984, 2004), clickable=False, enabled=True)]
    )
    events: list[dict] = []
    cli._tap_start_if_present(screen, events.append, phone=phone, user=11, deadline=time.monotonic() + 5.0)
    assert tapped == ["input tap 948 1968"]
    assert events == [{"t": "info", "name": "tapped", "label": "Start"}]

    # Empty and partial shell dumps must never raise ParseError.
    tapped.clear()
    cli._tap_start_if_present(None, [].append, phone=phone, user=11, deadline=time.monotonic() + 0.5)
    assert any("uiautomator dump" in cmd for cmd in tapped)

    phone.shell = lambda *_args, **_kwargs: "<hierarchy><node"
    cli._tap_start_if_present(SimpleNamespace(elements=lambda: []), pytest.fail, phone=phone, user=11,
                              deadline=time.monotonic() + 0.5)

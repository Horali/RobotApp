"""Getting the clip into a space's gallery (PLAN §6.1) and the sing-box profile (PLAN §4.4)."""

import json
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from robotapp.fake import FakePhone, fake_guard
from robotapp.log import Secret
from robotapp.media import media_store, push_video, video_length
from robotapp.vpn import Proxy, build_config, import_link, serve_once


def test_the_owner_users_clip_is_pushed_and_indexed(tmp_path) -> None:
    clip = tmp_path / "clip.mp4"
    clip.write_bytes(b"fake video")
    phone = FakePhone(guard=fake_guard())
    remote = push_video(phone, clip, 0)                     # G2G's owner user: a plain adb push
    assert remote.startswith("/storage/emulated/0/DCIM/Camera/VID_")
    assert "robot" not in remote.lower()
    assert remote.endswith(".mp4")
    assert phone.pushes == [(str(clip), remote)]
    assert any("scan_volume" in command for command in phone.commands)
    assert any("content query --user 0 --uri content://media/external/video/media" in command for command in phone.commands)


def test_a_secondary_users_clip_goes_in_through_that_spaces_browser(tmp_path, monkeypatch) -> None:
    """SELinux refuses `adb push` into another user's storage (“/storage/emulated/11: Permission
    denied”, measured 2026-11-20), so the space's own Chrome downloads the clip instead: the only
    writer that has that user's storage."""
    from robotapp import media as media_module

    clip = tmp_path / "clip.mp4"
    clip.write_bytes(b"fake video")
    phone = FakePhone(guard=fake_guard())

    class Serving:
        def __enter__(self):
            return "http://192.168.1.16:9999/clip.mp4"

        def __exit__(self, *exc):
            return False

    monkeypatch.setattr(media_module, "_serve_file", lambda *a, **k: Serving())
    monkeypatch.setattr("time.sleep", lambda s: None)
    seen = {"n": 0}

    def fake_uri(ph, user, remote):
        seen["n"] += 1
        return "content://media/external/video/media/7" if seen["n"] > 1 else None

    monkeypatch.setattr(media_module, "find_media_uri", fake_uri)
    remote = media_module.push_video(phone, clip, 11, name="clip.mp4")
    assert remote == "/storage/emulated/11/Download/clip.mp4"
    # the file is reached over device loopback (a LAN address would go through the space's VPN)
    assert any(c.startswith("reverse tcp:") for c in phone.commands)
    assert any("am start --user 11" in c and "http://127.0.0.1:" in c for c in phone.commands)
    assert phone.pushes == []                               # no adb push was attempted

    # the URL's port and the reverse port match: the browser reaches the laptop, not the LAN
    import re

    start = next(c for c in phone.commands if "am start --user 11" in c)
    url_port = re.search(r"127\.0\.0\.1:(\d+)", start).group(1)
    assert any(c == f"reverse tcp:{url_port} tcp:{url_port}" for c in phone.commands)


def test_secondary_user_clip_stages_via_mediastore_without_browser(tmp_path) -> None:
    clip = tmp_path / "clip.mp4"
    clip.write_bytes(b"fake video")
    phone = FakePhone(guard=fake_guard())
    phone.expect(
        r"content query .*--projection _id:_size:duration",
        f"Row: 0 _id=74, _size={len(b'fake video')}, duration=50800",
    )
    phone.expect(r"content query .*--projection _id --where", "Row: 0 _id=74")

    remote = push_video(phone, clip, 10, name="robot-1.mp4")

    assert remote == "/storage/emulated/10/DCIM/Camera/robot-1.mp4"
    assert phone.pushes == [(str(clip), "/data/local/tmp/robot-1.mp4")]
    assert "content write --user 10 --uri content://media/external/video/media/74 < /data/local/tmp/robot-1.mp4" in phone.commands
    assert "rm -f /data/local/tmp/robot-1.mp4" in phone.commands
    assert not any("com.android.chrome" in c for c in phone.commands)


def test_secondary_user_mediastore_failure_cleans_up_and_falls_back_to_browser(tmp_path, monkeypatch) -> None:
    from robotapp import media as media_module

    clip = tmp_path / "clip.mp4"
    clip.write_bytes(b"fake video")
    phone = FakePhone(guard=fake_guard())
    phone.expect(r"content query .*--projection _id:_size:duration", "Row: 0 _id=74, _size=0, duration=NULL")
    phone.expect(r"content query .*--projection _id --where", "Row: 0 _id=74")

    class Serving:
        def __enter__(self):
            return "http://192.168.1.16:9999/robot-1.mp4"

        def __exit__(self, *exc):
            return False

    monkeypatch.setattr(media_module, "_serve_file", lambda *a, **k: Serving())
    monkeypatch.setattr("time.sleep", lambda s: None)
    seen = {"n": 0}

    def fake_uri(ph, user, remote):
        seen["n"] += 1
        return "content://media/external/video/media/8" if seen["n"] > 1 else None

    monkeypatch.setattr(media_module, "find_media_uri", fake_uri)
    remote = media_module.push_video(phone, clip, 10, name="robot-1.mp4")

    assert remote == "/storage/emulated/10/Download/robot-1.mp4"
    assert "rm -f /data/local/tmp/robot-1.mp4" in phone.commands
    assert "content delete --user 10 --uri content://media/external/video/media/74" in phone.commands
    assert any("am start --user 10" in c and "com.android.chrome" in c for c in phone.commands)


def test_a_missing_clip_is_an_error(tmp_path) -> None:
    with pytest.raises(FileNotFoundError):
        push_video(FakePhone(guard=fake_guard()), tmp_path / "nope.mp4", 11)


def test_media_store_is_per_user() -> None:
    assert media_store(11) == "/storage/emulated/11"


def test_video_length_without_ffprobe_is_unknown(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr("robotapp.media.shutil.which", lambda name: None)
    assert video_length(tmp_path / "x.mp4") is None


def test_an_http_proxy_becomes_an_http_outbound() -> None:
    config = build_config(Proxy("208.214.162.185", 50100, "user1", Secret("proxy-pass"), "http"))
    outbound = config["outbounds"][0]
    assert outbound["type"] == "http"
    assert outbound["server"] == "208.214.162.185"
    assert outbound["server_port"] == 50100
    assert outbound["username"] == "user1"
    assert outbound["password"] == "proxy-pass"  # the config must carry it: sing-box needs it
    assert config["route"]["final"] == "proxy"
    assert config["route"]["rules"] == [
        {"action": "sniff"},
        {"protocol": "dns", "action": "hijack-dns"},
        {"protocol": "quic", "action": "reject"},
        {"network": "udp", "port": [80, 443], "action": "reject"},
    ]


def test_a_socks_proxy_becomes_a_socks_outbound() -> None:
    config = build_config(Proxy("1.2.3.4", 50101, "u", Secret("p"), "socks5"))
    assert config["outbounds"][0]["type"] == "socks"
    assert config["outbounds"][0]["version"] == "5"


def test_dns_rides_https_through_the_proxy_never_port_53() -> None:
    """Measured through the Virginia proxy on 2026-11-20: CONNECT to :443 answers 200, CONNECT to
    :53 answers 403 - the proxy blocks DNS on port 53. With the old tcp/53 DNS no hostname resolved
    (Google's account-add said "Something went wrong" while raw-IP pages still loaded), so the DNS
    must go over HTTPS on 443, through the proxy."""
    config = build_config(Proxy("208.214.162.185", 50100, "u", Secret("p"), "http"))
    (server,) = config["dns"]["servers"]
    assert server["type"] == "https"
    assert server["server_port"] == 443
    assert server["path"] == "/dns-query"
    assert server["detour"] == "proxy"          # never the home connection: that would leak DNS
    assert config["dns"]["final"] == "proxy-dns"
    assert all(s.get("server_port") != 53 for s in config["dns"]["servers"])


def test_a_dropped_adb_says_the_vpn_is_down_instead_of_crashing() -> None:
    """Seen 2026-11-20: `dumpsys` answered 'error: closed' mid-job and the whole command died. An
    unreadable phone must read as 'not up', which every caller already handles."""
    from robotapp.vpn import vpn_state

    class DroppedPhone:
        def shell(self, command: str, timeout: int = 60) -> str:
            raise RuntimeError("adb failed (1): error: closed")

        def settings_get(self, namespace: str, key: str, user: int) -> str:
            return ""

    state = vpn_state(DroppedPhone(), 11)
    assert state["up"] is False and "could not read" in str(state["detail"])


def test_the_import_confirmation_is_answered_before_the_profile_list_counts() -> None:
    """SFA asks "Are you sure to import remote profile <host>?" and the profile list behind that
    dialog stays readable. A plain "Profiles is on screen" check answered yes, left the dialog
    unanswered and the space got no tunnel (on the phone, 2026-11-20)."""
    from robotapp.ui import Element
    from robotapp.vpn import sfa_import

    def el(text: str) -> Element:
        return Element(text=text, bounds=(0, 1400, 1080, 1560), clickable=True)

    class ImportScreen:
        def __init__(self) -> None:
            self.dialog = True
            self.taps: list[str] = []

        def elements(self) -> list[Element]:
            rows = [Element(text="Profiles", bounds=(0, 100, 1080, 200))]   # behind the dialog
            if self.dialog:
                rows += [el("Are you sure to import remote profile 192.168.1.16:50877?"),
                         el("Cancel"), el("OK")]
            return rows

        def tap(self, element) -> None:
            self.taps.append(element.text or "")
            if (element.text or "") == "OK":
                self.dialog = False

    screen = ImportScreen()
    phone = FakePhone(guard=fake_guard())
    assert sfa_import(phone, screen, "http://192.168.1.16:50877/tok/config.json", 11) is True
    assert screen.taps, "the dialog was never answered"
    assert screen.taps[0] == "OK"


def test_the_import_link_encodes_the_url() -> None:
    link = import_link("http://192.168.1.5:8080/tok/config.json")
    assert link.startswith("sing-box://import-remote-profile?url=")
    assert ":" not in link.split("url=")[1]
    assert "%3A" in link


def test_the_config_is_served_once_at_a_random_path() -> None:
    config = {"log": {"level": "warn"}}
    with serve_once(config, seconds=5) as (url, served):
        body = json.loads(urllib.request.urlopen(url, timeout=5).read())
        assert body == config
        assert served["done"] is True
        base = url.rsplit("/", 2)[0]
        with pytest.raises(urllib.error.HTTPError) as caught:
            urllib.request.urlopen(base + "/config.json", timeout=5)
        assert caught.value.code == 404


def test_vpn_state_matches_only_the_requested_user() -> None:
    """User 10's connected tunnel must not make user 12 look connected (measured 2026-11-23)."""
    from robotapp.vpn import vpn_state

    connectivity = (
        "  4: VpnNetworkProvider:0\n"
        "  35: VpnNetworkProvider:10\n"
        "  34: VpnNetworkProvider:12\n"
        "  NetworkAgentInfo{network{153} ni{VPN CONNECTED extra: } "
        "Uids: <{1000000-1099999}> OwnerUid: 1010238 AdminUids: [1010238]}\n"
    )
    phone = FakePhone(guard=fake_guard())
    phone.expect(r"dumpsys connectivity", connectivity)
    phone.expect(r"settings get --user 10 secure always_on_vpn_app", "io.nekohasekai.sfa")
    phone.expect(r"settings get --user 10 secure always_on_vpn_lockdown", "1")
    phone.expect(r"settings get --user 12 secure always_on_vpn_app", "io.nekohasekai.sfa")
    phone.expect(r"settings get --user 12 secure always_on_vpn_lockdown", "1")
    phone.expect(r"settings get --user 11 secure always_on_vpn_app", "io.nekohasekai.sfa")
    phone.expect(r"settings get --user 11 secure always_on_vpn_lockdown", "1")

    assert vpn_state(phone, 10)["up"] is True
    assert vpn_state(phone, 12)["up"] is False
    assert vpn_state(phone, 11)["up"] is False


def test_vpn_state_still_accepts_output_without_uids() -> None:
    from robotapp.vpn import vpn_state

    phone = FakePhone(guard=fake_guard())
    phone.expect(r"dumpsys connectivity", "NetworkAgentInfo{ni{VPN CONNECTED}}")
    phone.expect(r"settings get --user 11 secure always_on_vpn_app", "io.nekohasekai.sfa")
    phone.expect(r"settings get --user 11 secure always_on_vpn_lockdown", "1")
    assert vpn_state(phone, 11)["up"] is True


def test_sfa_import_raises_on_error_dialog_instead_of_tapping_ok() -> None:
    from robotapp.ui import Element
    from robotapp.vpn import sfa_import

    def el(text: str) -> Element:
        return Element(text=text, bounds=(0, 1400, 1080, 1560), clickable=True)

    class ErrorScreen:
        def __init__(self) -> None:
            self.taps: list[str] = []

        def elements(self) -> list[Element]:
            return [el("Error"), el("connect: connection refused"), el("OK")]

        def tap(self, element) -> None:
            self.taps.append(element.text or "")

    screen = ErrorScreen()
    phone = FakePhone(guard=fake_guard())
    with pytest.raises(RuntimeError, match="import failed"):
        sfa_import(phone, screen, "http://127.0.0.1:50877/tok/config.json", 10)
    assert "OK" not in screen.taps


def test_sfa_import_waits_past_empty_dashboard_until_create_completes(monkeypatch) -> None:
    from robotapp.ui import Element
    from robotapp.vpn import sfa_import

    monkeypatch.setattr("time.sleep", lambda s: None)

    def el(text: str) -> Element:
        return Element(text=text, bounds=(0, 1400, 1080, 1560), clickable=True)

    class StagedImportScreen:
        def __init__(self) -> None:
            self.step = 0
            self.taps: list[str] = []

        def elements(self) -> list[Element]:
            # First read shows empty Dashboard + Profiles before the Check Update / import dialogs render.
            if self.step == 0:
                self.step = 1
                return [el("Dashboard"), el("Profiles"), el("No profiles configured")]
            if self.step == 1:
                return [el("Check Update"), el("No, thanks"), el("OK"), el("Dashboard"), el("Profiles")]
            if self.step == 2:
                return [el("Are you sure to import remote profile 127.0.0.1:50877?"), el("Cancel"), el("OK")]
            if self.step == 3:
                return [el("Create")]
            return [el("Edit Profile")]

        def tap(self, element) -> None:
            label = element.text or ""
            self.taps.append(label)
            if label == "No, thanks":
                self.step = 2
            elif label == "OK":
                self.step = 3
            elif label == "Create":
                self.step = 4

    screen = StagedImportScreen()
    assert sfa_import(FakePhone(guard=fake_guard()), screen, "http://127.0.0.1:50877/tok/config.json", 12) is True
    assert screen.taps == ["No, thanks", "OK", "Create"]


def test_setup_vpn_uses_adb_reverse_loopback_for_import(monkeypatch) -> None:
    from robotapp.cli import setup_vpn
    from robotapp.config import Settings
    from robotapp.fake import FakeScreen
    from robotapp.vpn import SFA_PACKAGE, vpn_state as real_vpn_state  # noqa: F401
    import robotapp.vpn as vpn_module

    phone = FakePhone(guard=fake_guard())
    imported_urls: list[str] = []

    class FakeChameleon:
        def proxy(self, proxy_id: str) -> dict:
            return {
                "host": "65.195.107.138",
                "port": 50100,
                "username": "u",
                "password": Secret("p"),
                "protocol": "http",
            }

    def fake_sfa_import(ph, scr, url, user, emit):
        imported_urls.append(url)
        urllib.request.urlopen(url, timeout=5).read()
        return True

    monkeypatch.setattr(vpn_module, "sfa_import", fake_sfa_import)
    monkeypatch.setattr(
        vpn_module,
        "vpn_state",
        lambda ph, u: {"up": True, "always_on_app": "io.nekohasekai.sfa", "lockdown": True, "detail": "ok"},
    )
    monkeypatch.setattr("time.sleep", lambda s: None)

    events: list[dict] = []
    state = setup_vpn(phone, FakeScreen(), FakeChameleon(), Settings(), 10, "proxy-1", events.append)
    assert state["up"] is True
    assert imported_urls and imported_urls[0].startswith("http://127.0.0.1:")
    assert any(c.startswith("reverse tcp:") for c in phone.commands)
    assert any("settings delete --user 10 secure always_on_vpn_app" in c for c in phone.commands)
    assert any(f"pm clear --user 10 {SFA_PACKAGE}" in c for c in phone.commands)
    assert phone.commands.count(f"am force-stop --user 10 {SFA_PACKAGE}") >= 2
    assert f"monkey -p {SFA_PACKAGE} --user 10 1" in phone.commands
    assert any(e.get("name") == "profile import" and e.get("fetched") is True and str(e.get("url_host", "")).startswith("127.0.0.1:") for e in events)


def test_tap_start_ignores_disconnected_vpn_notification() -> None:
    from robotapp.cli import _tap_start_if_present
    from robotapp.ui import Element

    class RecordingScreen:
        def __init__(self, elems: list[Element]) -> None:
            self._elems = elems
            self.taps: list[Element] = []

        def elements(self) -> list[Element]:
            return self._elems

        def tap(self, element: Element) -> None:
            self.taps.append(element)

    notif = Element(
        text="",
        desc="Android System notification: Disconnected from always-on VPN",
        bounds=(204, 30, 252, 78),
        enabled=True,
    )
    dash = Element(text="Dashboard", bounds=(0, 2200, 270, 2350), clickable=True)
    events: list[dict] = []
    screen1 = RecordingScreen([notif, dash])
    _tap_start_if_present(screen1, events.append)
    assert screen1.taps == [dash]
    assert events[-1].get("label") == "Dashboard"

    start_fab = Element(text="", desc="Start", bounds=(864, 1950, 1020, 2106), clickable=True)
    events2: list[dict] = []
    screen2 = RecordingScreen([notif, start_fab, dash])
    _tap_start_if_present(screen2, events2.append)
    assert screen2.taps == [start_fab]
    assert events2[-1].get("label") == "Start"

    enable_fab = Element(text="Enable", desc="", bounds=(864, 1950, 1020, 2106), clickable=True)
    events3: list[dict] = []
    screen3 = RecordingScreen([notif, enable_fab, dash])
    _tap_start_if_present(screen3, events3.append)
    assert screen3.taps == [enable_fab]
    assert events3[-1].get("label") == "Enable"


def test_setup_vpn_protocol_override_writes_socks5_config(monkeypatch) -> None:
    from robotapp.cli import setup_vpn
    from robotapp.config import Settings
    from robotapp.fake import FakeScreen
    import robotapp.vpn as vpn_module

    phone = FakePhone(guard=fake_guard())
    served_configs: list[dict] = []

    class FakeChameleon:
        def proxy(self, proxy_id: str) -> dict:
            return {
                "host": "65.195.107.138",
                "port": 50100,
                "username": "u",
                "password": Secret("p"),
                "protocol": "http",
            }

    def fake_sfa_import(ph, scr, url, user, emit):
        served_configs.append(json.loads(urllib.request.urlopen(url, timeout=5).read()))
        return True

    monkeypatch.setattr(vpn_module, "sfa_import", fake_sfa_import)
    monkeypatch.setattr(
        vpn_module,
        "vpn_state",
        lambda ph, u: {"up": True, "always_on_app": "io.nekohasekai.sfa", "lockdown": True, "detail": "ok"},
    )
    monkeypatch.setattr("time.sleep", lambda s: None)

    state = setup_vpn(
        phone, FakeScreen(), FakeChameleon(), Settings(), 10, "proxy-1", lambda e: None, protocol="socks5"
    )
    assert state["up"] is True
    assert served_configs[0]["outbounds"][0]["type"] == "socks"
    assert served_configs[0]["outbounds"][0]["version"] == "5"


def test_sfa_import_ignores_tiktok_substring_ok_and_dismisses_play_sheet(monkeypatch) -> None:
    from robotapp.ui import Element
    from robotapp.vpn import SFA_PACKAGE, sfa_import

    monkeypatch.setattr("time.sleep", lambda s: None)

    def el(text: str = "", desc: str = "", clickable: bool = True) -> Element:
        return Element(text=text, desc=desc, bounds=(0, 1400, 1080, 1560), clickable=clickable)

    class PlayBlockingImportScreen:
        def __init__(self) -> None:
            self.step = 0
            self.taps: list[str] = []

        def elements(self) -> list[Element]:
            if self.step == 0:
                return [
                    el(text="Google Play", clickable=False),
                    el(desc="Dismiss update dialog"),
                    el(text="TikTok needs to download additional files...", clickable=False),
                    el(desc="App: TikTok - Videos, Shop & LIVE", clickable=False),
                    el(text="Download from Play"),
                ]
            if self.step == 1:
                return [el("Check Update", clickable=False), el("No, thanks"), el("OK"), el("Dashboard", clickable=False)]
            if self.step == 2:
                return [el("Are you sure to import remote profile 127.0.0.1:56381?", clickable=False), el("Cancel"), el("OK")]
            if self.step == 3:
                return [el("Create")]
            return [el("Edit Profile", clickable=False)]

        def tap(self, element: Element) -> None:
            label = element.text or element.desc
            self.taps.append(label)
            if label == "Dismiss update dialog":
                self.step = 1
            elif label == "No, thanks":
                self.step = 2
            elif label == "OK":
                self.step = 3
            elif label == "Create":
                self.step = 4

    phone = FakePhone(guard=fake_guard())
    screen = PlayBlockingImportScreen()
    assert sfa_import(phone, screen, "http://127.0.0.1:56381/tok/config.json", 10) is True
    assert screen.taps == ["Dismiss update dialog", "No, thanks", "OK", "Create"]
    assert any(SFA_PACKAGE in c for c in phone.commands)


def test_find_media_uri_matches_chrome_duplicate_suffix() -> None:
    from robotapp.media import find_media_uri

    target = "/storage/emulated/10/Download/robot-20261203-044932.mp4"

    class StubPhone(FakePhone):
        def __init__(self, reply: str) -> None:
            super().__init__(guard=fake_guard())
            self._reply = reply

        def shell(self, command: str, timeout: int = 30) -> str:
            self.commands.append(command)
            return self._reply

    assert find_media_uri(
        StubPhone("Row: 0 _id=59, _display_name=robot-20261203-044932.mp4"), 10, target
    ) == "content://media/external/video/media/59"
    assert find_media_uri(
        StubPhone("Row: 0 _id=60, _display_name=robot-20261203-044932 (1).mp4"), 10, target
    ) == "content://media/external/video/media/60"
    assert find_media_uri(
        StubPhone("Row: 0 _id=61, _display_name=robot-20261203-044932 (bad).mp4"), 10, target
    ) is None
    assert find_media_uri(
        StubPhone(
            "Row: 0 _id=60, _display_name=robot-20261203-044932 (1).mp4\n"
            "Row: 1 _id=59, _display_name=robot-20261203-044932.mp4"
        ),
        10,
        target,
    ) == "content://media/external/video/media/59"


def test_build_config_failover_wraps_http_and_socks5_in_urltest() -> None:
    from robotapp.secrets import Secret
    from robotapp.vpn import Proxy, build_config

    cfg = build_config(
        Proxy(host="1.2.3.4", port=50100, username="u", password=Secret("p"), protocol="http"),
        failover=True,
    )
    assert cfg["route"]["final"] == "proxy"
    assert cfg["dns"]["servers"][0]["detour"] == "proxy"
    urltest = cfg["outbounds"][0]
    assert urltest["type"] == "urltest"
    assert urltest["tag"] == "proxy"
    assert urltest["outbounds"] == ["proxy-http", "proxy-socks"]
    assert [o["type"] for o in cfg["outbounds"][1:]] == ["http", "socks"]
    assert cfg["outbounds"][2]["version"] == "5"


def test_setup_vpn_uses_failover_by_default_and_falls_back_on_import_error(monkeypatch) -> None:
    from robotapp.cli import setup_vpn
    from robotapp.config import Settings
    from robotapp.fake import FakeScreen
    from robotapp.secrets import Secret
    import robotapp.vpn as vpn_module

    phone = FakePhone(guard=fake_guard())
    served_configs: list[dict] = []

    class FakeChameleon:
        def proxy(self, proxy_id: str) -> dict:
            return {
                "host": "1.2.3.4",
                "port": 50100,
                "username": "u",
                "password": Secret("p"),
                "protocol": "http",
            }

    def flaky_sfa_import(ph, scr, url, user, emit):
        cfg = json.loads(urllib.request.urlopen(url, timeout=5).read())
        served_configs.append(cfg)
        if cfg["outbounds"][0]["type"] == "urltest":
            raise RuntimeError("urltest rejected by SFA")
        return True

    monkeypatch.setattr(vpn_module, "sfa_import", flaky_sfa_import)
    monkeypatch.setattr(
        vpn_module,
        "vpn_state",
        lambda ph, u: {"up": True, "always_on_app": "io.nekohasekai.sfa", "lockdown": True, "detail": "ok"},
    )
    monkeypatch.setattr("time.sleep", lambda s: None)

    state = setup_vpn(phone, FakeScreen(), FakeChameleon(), Settings(), 10, "proxy-1", lambda e: None)
    assert state["up"] is True
    assert [c["outbounds"][0]["type"] for c in served_configs] == ["urltest", "http"]
    assert "input keyevent KEYCODE_WAKEUP" in phone.commands
    assert "wm dismiss-keyguard" in phone.commands


def test_always_on_and_reset_sfa_whitelist_sfa_in_doze() -> None:
    from robotapp.vpn import SFA_PACKAGE, always_on, reset_sfa

    phone = FakePhone(guard=fake_guard())
    always_on(phone, 10)
    reset_sfa(phone, 10)
    assert phone.commands.count(f"dumpsys deviceidle whitelist +{SFA_PACKAGE}") == 2


def test_vpn_state_reports_down_when_sfa_process_is_dead() -> None:
    from robotapp.vpn import SFA_PACKAGE, vpn_state

    connectivity = (
        "  NetworkAgentInfo{network{153} ni{VPN CONNECTED} "
        "Uids: <{1000000-1099999}>}\n"
    )
    phone = FakePhone(guard=fake_guard())
    phone.expect(r"dumpsys connectivity", connectivity)
    phone.expect(r"ps -A -o UID,ARGS", "  UID ARGS\n    0 com.android.systemui\n")
    phone.expect(r"always_on_vpn_app", SFA_PACKAGE)
    phone.expect(r"always_on_vpn_lockdown", "1")

    state = vpn_state(phone, 10)
    assert state["sfa_alive"] is False
    assert state["up"] is False

    phone_live = FakePhone(guard=fake_guard())
    phone_live.expect(r"dumpsys connectivity", connectivity)
    phone_live.expect(r"ps -A -o UID,ARGS", f"  UID ARGS\n1010238 {SFA_PACKAGE}\n")
    phone_live.expect(r"always_on_vpn_app", SFA_PACKAGE)
    phone_live.expect(r"always_on_vpn_lockdown", "1")
    live_state = vpn_state(phone_live, 10)
    assert live_state["sfa_alive"] is True
    assert live_state["up"] is True


def test_ensure_vpn_restarts_dead_sfa_before_full_rebuild(monkeypatch) -> None:
    from robotapp.cli import ensure_vpn
    from robotapp.config import Settings
    from robotapp.vpn import SFA_PACKAGE
    import robotapp.vpn as vpn_module

    phone = FakePhone(guard=fake_guard())
    states = iter([
        {"up": False, "sfa_alive": False, "always_on_app": SFA_PACKAGE, "lockdown": True, "detail": "dead"},
        {"up": True, "sfa_alive": True, "always_on_app": SFA_PACKAGE, "lockdown": True, "detail": "ok"},
    ])
    monkeypatch.setattr(vpn_module, "vpn_state", lambda ph, u: next(states))
    rebuilds: list[int] = []
    events: list[dict] = []

    ok = ensure_vpn(
        phone, None, None, Settings(), 10, "p1", events.append,
        rebuild=lambda: rebuilds.append(1) or {"up": True}, sleep=lambda s: None,
    )
    assert ok is True
    assert rebuilds == []
    assert any(SFA_PACKAGE in c and ("monkey" in c or "start" in c) for c in phone.commands)
    assert f"dumpsys deviceidle whitelist +{SFA_PACKAGE}" in phone.commands


def test_cmd_leave_space_works_outside_window(tmp_path, monkeypatch, capsys) -> None:
    import robotapp.cli as cli

    phone = FakePhone(guard=fake_guard())
    phone.current = 10
    phone.user_rows = ["Users:", "\tUserInfo{0:Owner:c13} running", "\tUserInfo{10:Speed Clips:410} running"]
    monkeypatch.setattr(cli.Settings, "load", classmethod(lambda cls: cls(data_dir=tmp_path)))
    monkeypatch.setattr(cli, "PhoneLock", lambda *a, **k: cli.PhoneLock(path=tmp_path / "phone.lock", fallback=tmp_path / "fb.lock") if False else type("_L", (), {"acquire": lambda s, wait_s=60: None, "release": lambda s: True})())
    monkeypatch.setattr(cli, "build", lambda args, settings: (phone, settings))
    monkeypatch.setattr(cli, "require_window", lambda: (_ for _ in ()).throw(AssertionError("window checked")))
    monkeypatch.setattr("time.sleep", lambda s: None)

    rc = cli.main(["leave-space"])
    assert rc == 0
    assert "am switch-user 0" in phone.commands
    assert "am stop-user -f 10" in phone.commands
    out = capsys.readouterr().out
    assert '"current_user": 0' in out


def test_cmd_leave_space_works_with_strict_outside_window_guard_and_stops_space_before_tz(tmp_path, monkeypatch, capsys) -> None:
    """Real regression from 2026-12-10 03:21 WIB & 75+ robot_watch alerts: strict WindowGuard must not strand user 11."""
    from datetime import datetime
    import robotapp.cli as cli
    from robotapp.window import WIB, WindowGuard

    monkeypatch.delenv("ROBOTAPP_BUILD_MODE", raising=False)
    strict_guard = WindowGuard(clock=lambda: datetime(2026, 12, 10, 10, 5, tzinfo=WIB), allow_outside=False)
    phone = FakePhone(guard=strict_guard)
    phone.current = 11
    phone.zone = "America/New_York"
    phone.user_rows = ["Users:", "\tUserInfo{0:Owner:c13} running", "\tUserInfo{11:US 1:410} running"]
    monkeypatch.setattr(cli.Settings, "load", classmethod(lambda cls: cls(data_dir=tmp_path)))
    monkeypatch.setattr(cli, "PhoneLock", lambda *a, **k: type("_L", (), {"acquire": lambda s, wait_s=60: None, "release": lambda s: True})())
    monkeypatch.setattr(cli, "build", lambda args, settings: (phone, settings))
    monkeypatch.setattr("time.sleep", lambda s: None)

    rc = cli.main(["leave-space"])
    assert rc == 0
    assert phone.current == 0
    assert phone.zone == "Asia/Jakarta"
    switch_idx = phone.commands.index("am switch-user 0")
    stop_idx = phone.commands.index("am stop-user -f 11")
    tz_idx = next(i for i, c in enumerate(phone.commands) if "Asia/Jakarta" in c)
    assert switch_idx < stop_idx < tz_idx
    assert '"current_user": 0' in capsys.readouterr().out


def test_push_image_owner_and_secondary_space(tmp_path) -> None:
    from robotapp.media import push_image

    img = tmp_path / "avatar.png"
    img.write_bytes(b"fake png bytes")

    phone0 = FakePhone(guard=fake_guard())
    remote0 = push_image(phone0, img, 0, name="avatar.png")
    assert remote0 == "/storage/emulated/0/Pictures/avatar.png"
    assert "robot" not in remote0.lower()
    assert phone0.pushes == [(str(img), remote0)]
    assert any("scan_volume" in c for c in phone0.commands)

    phone11 = FakePhone(guard=fake_guard())
    remote11 = push_image(phone11, img, 11, name="avatar.png")
    assert remote11 == "/storage/emulated/11/Pictures/avatar.png"
    assert phone11.pushes == [(str(img), "/data/local/tmp/avatar.png")]
    assert any("content write --user 11 --uri content://media/external/images/media/" in c for c in phone11.commands)

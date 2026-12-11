"""Phase 1 Stealth Environment tests: timezone isolation, radio/locale hygiene,
stay_on removal, router_ssid vs tun0 guards, doctor stealth checks, and Android 13
MediaProvider + FFmpeg anti-fingerprint sanitization."""

from __future__ import annotations

import subprocess
from datetime import datetime, timezone as dt_tz
from pathlib import Path

import pytest

from robotapp import doctor, media, sitting as sitting_mod, spaces, timezone as tz_mod, vpn
from robotapp.fake import FakePhone, FakeScreen, fake_guard
from robotapp.journal import Journal
from robotapp.post.base import PostSpec
from robotapp.window import WIB


# ---------------------------------------------------------------------------
# 1.2 Timezone: am stop-user -f on running secondary Spaces BEFORE flip
# ---------------------------------------------------------------------------
def test_timezone_stops_all_running_secondary_spaces_before_flip() -> None:
    phone = FakePhone(guard=fake_guard())
    phone.current = 12
    phone.user_rows = [
        "Users:",
        "\tUserInfo{0:Owner:c13} running",
        "\tUserInfo{10:Speed:410} running",
        "\tUserInfo{11:Vtubers:410} ",
        "\tUserInfo{12:Timmy:410} running",
    ]

    assert tz_mod.to_us(phone, "America/New_York") == "America/New_York"

    tz_idx = phone.commands.index("cmd alarm set-timezone America/New_York")
    before = phone.commands[:tz_idx]
    assert "am switch-user 0" in before
    assert "am stop-user -f 10" in before
    assert "am stop-user -f 12" in before
    assert "am stop-user -f 11" not in before  # already stopped
    assert phone.current == 0

    # Flip back to Jakarta also stops any running secondary Spaces first.
    phone.start_user(10)
    phone.start_user(12)
    phone.commands.clear()
    phone.current = 10
    assert tz_mod.to_jakarta(phone) == "Asia/Jakarta"
    tz_idx2 = phone.commands.index("cmd alarm set-timezone Asia/Jakarta")
    before2 = phone.commands[:tz_idx2]
    assert "am switch-user 0" in before2
    assert "am stop-user -f 10" in before2
    assert "am stop-user -f 12" in before2


# ---------------------------------------------------------------------------
# 1.2 Spaces: time_12_24=12, Airplane+Wi-Fi, location/scan OFF, non-EN IME off
# ---------------------------------------------------------------------------
def test_spaces_configure_and_silence_set_us_12h_clock_and_disable_scans() -> None:
    phone = FakePhone(guard=fake_guard())
    phone.expect(
        r"ime list -a -s --user 10",
        "com.facemoji.lite.transsion/com.baidu.simeji.SimejiIME\n"
        "com.google.android.inputmethod.pinyin/.PinyinIME\n"
        "com.github.uiautomator/.AdbKeyboard\n",
    )
    spaces.Spaces(phone).configure(10)
    joined = "\n".join(phone.commands)
    assert "settings --user 10 put system time_12_24 12" in joined
    assert "settings put global wifi_scan_always_enabled 0" in joined
    assert "settings put global ble_scan_always_enabled 0" in joined
    assert "ime disable --user 10 com.google.android.inputmethod.pinyin/.PinyinIME" in joined
    assert f"ime disable --user 10 {spaces.ADB_KEYBOARD_IME}" in joined


def test_enforce_radio_hygiene_enables_airplane_then_wifi_and_checks_http_proxy() -> None:
    phone = FakePhone(guard=fake_guard())
    phone.expect(r"cmd wifi status", 'Wifi is connected to "Brand_10_US"')
    phone.expect(r"settings get global airplane_mode_on", "1")
    phone.expect(r"settings get global wifi_scan_always_enabled", "0")
    phone.expect(r"settings get global ble_scan_always_enabled", "0")
    phone.expect(r"settings --user 10 get secure location_mode", "0")
    phone.expect(r"settings get global http_proxy", "null")

    res = spaces.enforce_radio_hygiene(phone, user_id=10, sleep=lambda _: None)
    assert res["ok"] is True
    assert res["wifi_connected"] is True
    assert res["time_12_24"] == "12"
    assert res["problems"] == []

    ap_idx = phone.commands.index("settings put global airplane_mode_on 1")
    wifi_idx = phone.commands.index("svc wifi enable")
    assert ap_idx < wifi_idx

    # If http_proxy is set, radio hygiene reports a hard problem.
    bad = FakePhone(guard=fake_guard())
    bad.expect(r"cmd wifi status", 'Wifi is connected to "Home"')
    bad.expect(r"settings get global http_proxy", "192.168.1.9:8080")
    res_bad = spaces.enforce_radio_hygiene(bad, user_id=10, sleep=lambda _: None)
    assert res_bad["ok"] is False
    assert any("http_proxy" in p for p in res_bad["problems"])


# ---------------------------------------------------------------------------
# 1.1 VPN: router_ssid mode, http_proxy hard guard, TikTok-on-tun warning, IP lock
# ---------------------------------------------------------------------------
def test_http_proxy_hard_guard_raises_and_clears() -> None:
    phone = FakePhone(guard=fake_guard())
    phone.expect(r"settings get global http_proxy", "10.0.0.5:8888")
    with pytest.raises(RuntimeError, match="Is-Mockip: 1"):
        vpn.assert_no_http_proxy(phone)

    # Clear path removes manual http_proxy cleanly.
    state = {"proxy": "10.0.0.5:8888"}
    orig_shell = phone.shell

    def dynamic_shell(cmd: str, timeout: int = 60) -> str:
        if cmd == "settings get global http_proxy":
            phone.commands.append(cmd)
            return state["proxy"]
        if cmd in ("settings delete global http_proxy", "settings put global http_proxy :0"):
            state["proxy"] = ":0"
        return orig_shell(cmd, timeout)

    phone.shell = dynamic_shell
    assert vpn.assert_no_http_proxy(phone, clear=True) == ""
    assert "settings delete global http_proxy" in phone.commands


def test_connect_router_ssid_avoids_vpn_and_blocks_leftover_tun() -> None:
    phone = FakePhone(guard=fake_guard())
    phone.expect(r"settings get global http_proxy", "null")
    phone.expect(r"cmd wifi status", 'Wifi is connected to "Brand_Speed_NY"')
    phone.expect(r"ip -o link show", "1: lo: <LOOPBACK,UP>\n2: wlan0: <BROADCAST,UP>")

    res = vpn.connect_router_ssid(phone, "Brand_Speed_NY", user=10, sleep=lambda _: None)
    assert res["ok"] is True
    assert res["mode"] == "router_ssid"
    assert res["ssid"] == "Brand_Speed_NY"
    assert res["tun_interfaces"] == []
    assert f"am force-stop --user 10 {vpn.SFA_PACKAGE}" in phone.commands

    # If tun0 is still active, router_ssid fails!
    leaky = FakePhone(guard=fake_guard())
    leaky.expect(r"cmd wifi status", 'Wifi is connected to "Brand_Speed_NY"')
    leaky.expect(r"ip -o link show", "1: lo: <LOOPBACK,UP>\n15: tun0: <POINTOPOINT,UP>")
    res_leaky = vpn.connect_router_ssid(leaky, "Brand_Speed_NY", sleep=lambda _: None)
    assert res_leaky["ok"] is False
    assert any("tun0" in p for p in res_leaky["problems"])


def test_tiktok_on_tun_emits_neutral_t1_note_and_strict_mode_blocks() -> None:
    phone = FakePhone(guard=fake_guard())
    phone.expect(r"ip -o link show", "1: lo: <LOOPBACK,UP>\n12: tun0: <POINTOPOINT,UP>")
    phone.expect(r"dumpsys connectivity", "NetworkAgentInfo VPN CONNECTED OwnerUid: 1000123")
    events: list[dict] = []

    res = vpn.check_network_mode_for_platforms(
        phone, 10, ["tiktok", "instagram"], mode="tun", emit=events.append
    )
    assert res["ok"] is True
    assert any(e.get("name") == "tiktok_on_tun" for e in events)
    assert any("on-device VPN active" in w and "optional pending Test T1" in w for w in res["warnings"])
    assert not any("Use-Vpn: 1" in w or "OpenWrt" in w for w in res["warnings"])

    with pytest.raises(RuntimeError, match="on-device VPN active"):
        vpn.check_network_mode_for_platforms(
            phone, 10, ["tiktok"], mode="tun", strict_tiktok_tun=True
        )

    # YouTube/Instagram only on tun emits no TikTok warning.
    events.clear()
    res_yt = vpn.check_network_mode_for_platforms(
        phone, 10, ["youtube", "instagram"], mode="tun", emit=events.append
    )
    assert res_yt["warnings"] == []


def test_static_ip_lock_refuses_drift_and_city_hop() -> None:
    vpn.verify_static_ip_lock("208.214.162.185", "208.214.162.185", brand="Speed", expected_city="New York", observed_city="new york")
    with pytest.raises(RuntimeError, match="static IP lock violation"):
        vpn.verify_static_ip_lock("208.214.162.185", "198.51.100.77", brand="Speed")
    with pytest.raises(RuntimeError, match="static city lock violation"):
        vpn.verify_static_ip_lock("208.214.162.185", "208.214.162.185", brand="Speed", expected_city="New York", observed_city="Virginia")


# ---------------------------------------------------------------------------
# 1.2 Sitting: stayon true never called; screen_off_timeout restored on exit
# ---------------------------------------------------------------------------
def test_sitting_never_calls_stayon_true_and_restores_screen_timeout(tmp_path) -> None:
    phone = FakePhone(guard=fake_guard())
    phone.expect(r"settings --user 10 get system screen_off_timeout", "180000")
    journal = Journal(tmp_path / "robot.db")
    sitting = sitting_mod.Sitting.from_json({
        "proto": 1,
        "job_id": "stealth-sit-1",
        "brand": "Speed",
        "user": 10,
        "network_mode": "router_ssid",
        "router_ssid": "Brand_Speed_NY",
        "posts": [{"upload_id": "u1", "platform": "unknown_platform", "video": str(tmp_path / "missing.mp4")}],
    })
    assert sitting.network_mode == "router_ssid"
    assert sitting.router_ssid == "Brand_Speed_NY"

    events: list[dict] = []
    phone.expect(r"cmd wifi status", 'Wifi is connected to "Brand_Speed_NY"')
    sitting_mod.run(sitting, phone, FakeScreen(), journal, chameleon=None, emit=events.append, dry_run=True)

    assert not any("svc power stayon true" in c for c in phone.commands)
    assert "input keyevent KEYCODE_WAKEUP" in phone.commands
    assert "settings --user 10 put system screen_off_timeout 300000" in phone.commands
    assert "settings --user 10 put system screen_off_timeout 180000" in phone.commands
    assert "settings put global stay_on_while_plugged_in 0" in phone.commands


# ---------------------------------------------------------------------------
# 1.1 & 1.2 Doctor: http_proxy problem, tun/IPv6/ADB/stay_on warnings, USB ADB flip
# ---------------------------------------------------------------------------
def test_doctor_flags_http_proxy_and_reports_tun_ipv6_and_adb_hygiene() -> None:
    phone = FakePhone(guard=fake_guard())
    phone.expect(r"getprop ro.product.model", "Infinix X6815D")
    phone.expect(r"getprop ro.build.version.release", "13")
    phone.expect(r"getprop ro.build.version.sdk", "33")
    phone.expect(r"settings get global http_proxy", "192.168.1.5:8080")
    phone.expect(r"ip -o link show", "1: lo: <LOOPBACK>\n14: tun0: <POINTOPOINT,UP>")
    phone.expect(r"ip -6 addr show scope global", "    inet6 2001:db8::42/64 scope global dynamic")
    phone.expect(r"settings get global adb_enabled", "1")
    phone.expect(r"settings get global adb_wifi_enabled", "1")
    phone.expect(r"settings get global stay_on_while_plugged_in", "7")

    rep = doctor.check(phone, moment=datetime(2026, 12, 7, 8, 0, tzinfo=WIB))
    assert rep.ok is False
    assert any("http_proxy" in p for p in rep.problems)
    assert any("tun0" in w and "optional pending Test T1" in w for w in rep.warnings)
    assert not any("Use-Vpn: 1" in w for w in rep.warnings)
    assert any("IPv6" in w for w in rep.warnings)
    assert any("adb_enabled=1" in w for w in rep.warnings)
    assert any("stay_on_while_plugged_in=7" in w for w in rep.warnings)
    text = doctor.format_report(rep)
    assert "stealth" in text and "warnings:" in text


def test_disable_usb_adb_safely_requires_wireless_tls() -> None:
    usb_phone = FakePhone(guard=fake_guard())
    usb_phone.serial = "0953925324001286"
    with pytest.raises(RuntimeError, match="non-wireless"):
        doctor.disable_usb_adb_safely(usb_phone)

    wifi_no_tls = FakePhone(guard=fake_guard())
    wifi_no_tls.serial = "192.168.1.52:38763"
    wifi_no_tls.expect(r"settings get global adb_wifi_enabled", "0")
    with pytest.raises(RuntimeError, match="adb_wifi_enabled"):
        doctor.disable_usb_adb_safely(wifi_no_tls)

    wifi_ok = FakePhone(guard=fake_guard())
    wifi_ok.serial = "192.168.1.52:38763"
    wifi_ok.expect(r"settings get global adb_wifi_enabled", "1")
    wifi_ok.expect(r"settings get global adb_enabled", "0")
    res = doctor.disable_usb_adb_safely(wifi_ok)
    assert res["ok"] is True
    assert "settings put global adb_enabled 0" in wifi_ok.commands


# ---------------------------------------------------------------------------
# 1.3 Media: Android 13 scan_volume + content query assert + FFmpeg sanitizer
# ---------------------------------------------------------------------------
def test_scan_media_volume_uses_android13_scan_volume_and_legacy_fallback() -> None:
    p13 = FakePhone(guard=fake_guard())
    p13.expect(r"getprop ro.build.version.sdk", "33")
    media.scan_media_volume(p13, 10, "/storage/emulated/10/DCIM/Camera/VID_1.mp4")
    assert "content call --user 10 --method scan_volume --uri content://media --arg external_primary" in p13.commands
    assert not any("MEDIA_SCANNER_SCAN_FILE" in c for c in p13.commands)

    p29 = FakePhone(guard=fake_guard())
    p29.expect(r"getprop ro.build.version.sdk", "29")
    media.scan_media_volume(p29, 0, "/storage/emulated/0/DCIM/Camera/VID_1.mp4")
    assert any("MEDIA_SCANNER_SCAN_FILE" in c for c in p29.commands)


def test_assert_media_indexed_fails_when_gallery_missing(tmp_path) -> None:
    phone = FakePhone(guard=fake_guard())
    phone.expect(r"content query .*media/external/video/media", "No result found.")
    with pytest.raises(RuntimeError, match="not indexed"):
        media.assert_media_indexed(phone, 0, "VID_missing.mp4", timeout_s=0.0, sleep=lambda _: None)


def test_sanitize_video_for_upload_strips_metadata_and_caches(tmp_path) -> None:
    ffmpeg = media.find_ffmpeg()
    ffprobe = media.find_ffprobe()
    if not ffmpeg or not ffprobe:
        pytest.skip("ffmpeg/ffprobe not installed")

    raw_mp4 = tmp_path / "dirty_clip.mp4"
    # Create a real tiny H.264/AAC MP4 carrying fake editor metadata and Lavf/x264 encoder strings.
    subprocess.run(
        [
            ffmpeg,
            "-y",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=c=blue:s=320x240:d=1:r=30",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=1:sample_rate=48000",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-metadata",
            "comment=CapCut_Test_Tag",
            "-metadata",
            "creation_time=2020-01-01T00:00:00Z",
            str(raw_mp4),
        ],
        check=True,
        timeout=60,
    )
    assert raw_mp4.exists() and raw_mp4.stat().st_size > 1024

    cache_dir = tmp_path / "cache"
    fixed_now = datetime(2026, 12, 7, 12, 30, 0, tzinfo=dt_tz.utc)
    clean_path = media.sanitize_video_for_upload(raw_mp4, cache_dir=cache_dir, now_utc=fixed_now)
    assert clean_path.exists() and clean_path.stat().st_size > 0
    assert clean_path.parent == cache_dir

    raw_bytes = clean_path.read_bytes()
    assert b"CapCut_Test_Tag" not in raw_bytes
    assert b"Lavf" not in raw_bytes
    assert b"x264 - core" not in raw_bytes

    info = media.probe_video_streams(clean_path)
    assert info["video_codec"] == "h264"
    assert info["pix_fmt"] == "yuv420p"
    tags = info["format_tags"]
    assert isinstance(tags, dict)
    assert str(tags.get("creation_time", "")).startswith("2026-12-07T12:")

    # Second call hits cache without re-encoding (same path and unchanged mtime).
    mtime1 = clean_path.stat().st_mtime_ns
    clean_path_2 = media.sanitize_video_for_upload(raw_mp4, cache_dir=cache_dir, now_utc=fixed_now)
    assert clean_path_2 == clean_path
    assert clean_path_2.stat().st_mtime_ns == mtime1

"""Focused regression tests for all 7 fixes from the 2026-12-10 live morning run."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from robotapp import cli, engage as engage_mod, popups, sitting as sitting_mod, ui, upload_watch, views as views_mod
from robotapp.adb import AdbPhone, XOS_LAUNCHER_PACKAGE
from robotapp.fake import FakePhone, FakeScreen, fake_guard
from robotapp.g2g import G2GSitting
from robotapp.human import Humanizer
from robotapp.journal import FAILED, POSTED, UNSURE, Journal
from robotapp.post.base import PostResult, PostSpec
from robotapp.post.instagram import INSTAGRAM, InstagramPoster
from robotapp.post.tiktok import TikTokPoster, tiktok_package

TIKTOK_TRILL = tiktok_package(0)
from robotapp.post.youtube import YOUTUBE, YouTubePoster
from robotapp.sitting import Sitting
from robotapp.ui import Element, FocusLostError, U2Screen
from robotapp.upload_watch import (
    STALLED_PROGRESS_S,
    STUCK_100_DONE_S,
    UploadProgressTracker,
    UploadStatus,
    parse_package_uids,
    parse_qtaguid_tx_bytes,
    parse_trafficcontroller_tx_bytes,
    read_app_tx_bytes,
)
from robotapp.warmup.tiktok import TikTokWarmup


def _el(
    text: str = "",
    desc: str = "",
    rid: str = "",
    bounds: tuple[int, int, int, int] = (0, 0, 100, 100),
    clickable: bool = False,
    enabled: bool = True,
) -> Element:
    return Element(text=text, desc=desc, resource_id=rid, bounds=bounds, clickable=clickable, enabled=enabled)


# ==============================================================================
# Issue 1: Wi-Fi ADB TX noise + per-UID TX + frozen-progress stall exit
# ==============================================================================
def test_parse_package_uids_and_trafficcontroller_and_qtaguid() -> None:
    pm_raw = (
        "package:com.google.android.youtube uid:10256\n"
        "package:com.ss.android.ugc.trill uid:10312\n"
    )
    assert parse_package_uids(pm_raw, [YOUTUBE, TIKTOK_TRILL], user=0) == {
        YOUTUBE: 10256,
        TIKTOK_TRILL: 10312,
    }
    assert parse_package_uids(pm_raw, [YOUTUBE], user=11) == {YOUTUBE: 1_110_256}

    tc_app_map = (
        "  mAppUidStatsMap:\n"
        "    uid rxBytes rxPackets txBytes txPackets\n"
        "    10256 12345 10 9876543 400\n"
        "    10999 100 1 99999999 500\n"
        "  mStatsMapA:\n"
    )
    assert parse_trafficcontroller_tx_bytes(tc_app_map, {10256}) == 9_876_543

    tc_stats_map = (
        "  mStatsMapA:\n"
        "    ifaceIndex ifaceName tag_hex uid_int cnt_set rxBytes rxPackets txBytes txPackets\n"
        "    2 lo 0x0 1110256 0 100 1 555555 5\n"
        "    3 tun0 0x0 1110256 0 200 2 444000 10\n"
        "    3 wlan0 0x0 10200 0 200 2 9999999 99\n"
    )
    assert parse_trafficcontroller_tx_bytes(tc_stats_map, {1_110_256}) == 444_000

    qtaguid = (
        "idx iface acct_tag_hex uid_tag_int cnt_set rx_bytes rx_packets tx_bytes tx_packets\n"
        "2 lo 0x0 10256 0 0 0 999999 1\n"
        "3 wlan0 0x0 10256 1 1000 5 777000 20\n"
        "4 wlan0 0x100 10256 1 1000 5 777000 20\n"
    )
    assert parse_qtaguid_tx_bytes(qtaguid, {10256}) == 777_000


def _phone_with_serial(serial: str) -> FakePhone:
    phone = FakePhone(guard=fake_guard())
    phone.serial = serial
    return phone


def test_read_app_tx_bytes_uses_uid_stat_and_rejects_wifi_adb_wlan0() -> None:
    wlan_only = (
        "Inter-| Receive | Transmit\n"
        "  wlan0: 1000 10 0 0 0 0 0 0 50000000 100 0 0 0 0 0 0\n"
    )
    wlan_and_tun = wlan_only + "  tun0: 1000 10 0 0 0 0 0 0 1234567 10 0 0 0 0 0 0\n"

    # 0. Android 13 `dumpsys netstats` BPF `mAppUidStatsMap` (real Infinix X6815D format) ignores uid 2000 ADB TX.
    netstats_phone = _phone_with_serial("192.168.1.52:5555")
    netstats_phone.expect(
        r"pm list packages -U --user 0",
        "package:com.google.android.youtube uid:10149\npackage:com.ss.android.ugc.trill uid:10200\n",
    )
    netstats_phone.expect(
        r"dumpsys netstats",
        "  mAppUidStatsMap:\n"
        "    uid rxBytes rxPackets txBytes txPackets\n"
        "    2000 3718589766 4957129 10100069054 11136647\n"
        "    10149 472660010 416170 131115433 257766\n"
        "    10200 1533178945 1541828 698159702 1250781\n"
        "  mStatsMapA:\n",
    )
    val0, src0 = read_app_tx_bytes(netstats_phone, [YOUTUBE, TIKTOK_TRILL], user=0)
    assert val0 == 131_115_433 + 698_159_702 and src0 == "netstats"

    # 1. Wi-Fi ADB + User 0 + working per-UID counter -> reads per-UID counter, ignores wlan0.
    wifi_phone = _phone_with_serial("192.168.1.52:5555")
    wifi_phone.expect(r"pm list packages -U --user 0", "package:com.ss.android.ugc.trill uid:10312\n")
    wifi_phone.expect(r"cat /proc/uid_stat/10312/tcp_snd", "888000\n")
    wifi_phone.expect(r"cat /proc/net/dev", wlan_only)
    val, src = read_app_tx_bytes(wifi_phone, [TIKTOK_TRILL], user=0)
    assert val == 888_000 and src == "uid_stat"

    # 2. Wi-Fi ADB + User 0 + NO per-UID counters -> refuses raw wlan0 so ADB polling cannot fake progress.
    wifi_no_uid = _phone_with_serial("192.168.1.52:5555")
    wifi_no_uid.expect(r"cat /proc/net/dev", wlan_only)
    val2, src2 = read_app_tx_bytes(wifi_no_uid, [TIKTOK_TRILL], user=0)
    assert val2 is None and src2 == "none"

    # 3. Wi-Fi ADB + secondary VPN space (user 11) + tun0 present -> tun0 fallback still works.
    wifi_vpn = _phone_with_serial("192.168.1.52:5555")
    wifi_vpn.expect(r"cat /proc/net/dev", wlan_and_tun)
    val3, src3 = read_app_tx_bytes(wifi_vpn, [INSTAGRAM], user=11)
    assert val3 == 1_234_567 and src3 == "tun"

    # 4. USB ADB + User 0 + no per-UID counters -> wlan0 fallback still allowed (no ADB over Wi-Fi).
    usb_phone = _phone_with_serial("0953925324001286")
    usb_phone.expect(r"cat /proc/net/dev", wlan_only)
    val4, src4 = read_app_tx_bytes(usb_phone, [TIKTOK_TRILL], user=0)
    assert val4 == 50_000_000 and src4 == "wlan"


def test_upload_tracker_exits_sticky_100_and_frozen_90_over_wifi_adb() -> None:
    # Over Wi-Fi ADB, wlan0 jumps +1,620 KB every poll, while per-UID app TX is flat (or None).
    wlan_bytes = [10_000_000]

    class _WifiPhone(FakePhone):
        def shell(self, command: str, timeout: int = 60) -> str:
            if "cat /proc/net/dev" in command:
                wlan_bytes[0] += 1_650_000
                return f"  wlan0: 0 0 0 0 0 0 0 0 {wlan_bytes[0]} 0 0 0 0 0 0 0\n"
            return ""

    phone = _WifiPhone(guard=fake_guard())
    phone.serial = "192.168.1.52:5555"

    # Sticky 100% (TikTok G2G case): completes cleanly once STUCK_100_DONE_S elapses despite wlan0 noise.
    t100 = UploadProgressTracker()
    notif_100 = lambda _p, _pkg, _u: UploadStatus(active=True, progress_pct=100.0, detail="Uploading 100%")
    s0 = t100.sample(phone, [TIKTOK_TRILL], user=0, now=100.0, notif_reader=notif_100)
    assert s0["sticky_100_done"] is False
    s_mid = t100.sample(phone, [TIKTOK_TRILL], user=0, now=110.0, notif_reader=notif_100)
    assert s_mid["sticky_100_done"] is False and s_mid["moving"] is False and s_mid["tx_kb_delta"] == 0.0
    s1 = t100.sample(phone, [TIKTOK_TRILL], user=0, now=100.0 + STUCK_100_DONE_S + 2.0, notif_reader=notif_100)
    assert s1["sticky_100_done"] is True and s1["active"] is False

    # Frozen 90% (YouTube G2G case): flags stalled after STALLED_PROGRESS_S despite wlan0 noise.
    t90 = UploadProgressTracker()
    notif_90 = lambda _p, _pkg, _u: UploadStatus(active=True, progress_pct=90.0, detail="Uploading 90%")
    r0 = t90.sample(phone, [YOUTUBE], user=0, now=200.0, notif_reader=notif_90)
    assert r0["stalled"] is False
    r1 = t90.sample(phone, [YOUTUBE], user=0, now=200.0 + STALLED_PROGRESS_S + 5.0, notif_reader=notif_90)
    assert r1["stalled"] is True and r1["moving"] is False

    # Real advancing per-UID TX keeps stalled=False even if progress_pct hasn't stepped yet.
    t_real = UploadProgressTracker()
    app_tx = [1_000_000]

    def _advancing_tx(_p, _pkgs, _u):
        app_tx[0] += 300_000
        return app_tx[0]

    t_real.sample(phone, [YOUTUBE], user=0, now=300.0, notif_reader=notif_90, tx_reader=_advancing_tx)
    r_live = t_real.sample(
        phone,
        [YOUTUBE],
        user=0,
        now=300.0 + STALLED_PROGRESS_S + 5.0,
        notif_reader=notif_90,
        tx_reader=_advancing_tx,
    )
    assert r_live["stalled"] is False and r_live["moving"] is True


def test_sitting_hold_exits_early_on_stalled_upload(tmp_path: Path) -> None:
    now = [0.0]

    def _sleep(sec: float) -> None:
        now[0] += sec

    sitting = Sitting(
        job_id="j-stall",
        brand="g2g",
        posts=[],
        user=0,
        release_file=str(tmp_path / "never.release"),
        hold_minutes=20.0,
    )
    events: list[dict] = []
    outcome = sitting_mod.hold(
        sitting,
        events.append,
        beat_s=10.0,
        progress=lambda: {
            "active": True,
            "moving": False,
            "stalled": True,
            "stalled_s": 185.0,
            "progress_pct": 90.0,
            "tx_kb_total": 0.0,
        },
        sleep=_sleep,
        clock=lambda: now[0],
    )
    assert outcome == "timeout"
    assert now[0] < 60.0  # exited immediately instead of burning 20+ min
    assert any(ev.get("t") == "warning" and ev.get("reason") == "upload_stalled" for ev in events)


def test_all_three_posters_exit_wait_uploaded_on_stalled_tracker(tmp_path: Path, monkeypatch) -> None:
    clock_now = [0.0]
    fake_time = SimpleNamespace(
        monotonic=lambda: clock_now[0],
        sleep=lambda s: clock_now.__setitem__(0, clock_now[0] + s),
        time=lambda: clock_now[0],
    )
    from robotapp.post import instagram as ig_mod, tiktok as tt_mod, youtube as yt_mod

    monkeypatch.setattr(yt_mod, "time", fake_time)
    monkeypatch.setattr(tt_mod, "time", fake_time)
    monkeypatch.setattr(ig_mod, "time", fake_time)

    stalled_snap = {
        "active": True,
        "moving": False,
        "stalled": True,
        "stalled_s": 185.0,
        "sticky_100_done": False,
        "progress_pct": 90.0,
        "tx_kb_total": 0.0,
        "notif_text": "Uploading 90%",
    }
    monkeypatch.setattr(UploadProgressTracker, "sample", lambda self, *a, **k: dict(stalled_snap))

    phone = FakePhone(guard=fake_guard())
    j = Journal(tmp_path / "robot.db")
    j.start_job("j1", "post")
    try:
        yt_screen = FakeScreen([_el("Uploading 90%"), _el("Home"), _el("Shorts")])
        yt = YouTubePoster(phone, yt_screen, j, "j1", user=0)
        with pytest.raises(RuntimeError, match="stalled"):
            yt._wait_uploaded()

        tt_screen = FakeScreen([_el("Uploading 90%"), _el("For You"), _el("Home")])
        tt = TikTokPoster(phone, tt_screen, j, "j1", user=0)
        with pytest.raises(RuntimeError, match="stalled"):
            tt._wait_uploaded()

        ig_screen = FakeScreen([_el("Reel uploading..."), _el("For you"), _el("Home")])
        ig = InstagramPoster(phone, ig_screen, j, "j1", user=11)
        with pytest.raises(RuntimeError, match="stalled"):
            ig._wait_shared()
    finally:
        j.close()


# ==============================================================================
# Issue 2: Force-stop finished social apps across ALL users, NEVER UNSURE/active
# ==============================================================================
def test_sitting_force_stops_user0_and_failed_apps_but_never_unsure(tmp_path: Path, monkeypatch) -> None:
    stopped: list[tuple[str, int]] = []

    class _TrackingPhone(FakePhone):
        def force_stop(self, package: str, user: int = 0) -> str:
            stopped.append((package, user))
            return super().force_stop(package, user)

    class _YtPosted:
        def __init__(self, *a, **k):
            pass

        def post(self, spec, dry_run=False):
            return PostResult(spec.upload_id, spec.platform, POSTED, url="https://youtube.com/shorts/abc123")

    class _TtFailed:
        def __init__(self, *a, **k):
            pass

        def post(self, spec, dry_run=False):
            return PostResult(spec.upload_id, spec.platform, FAILED, reason="pre-post error")

    class _IgUnsure:
        def __init__(self, *a, **k):
            pass

        def post(self, spec, dry_run=False):
            return PostResult(spec.upload_id, spec.platform, UNSURE, reason="upload pressed, not confirmed")

    monkeypatch.setattr(sitting_mod, "YouTubePoster", _YtPosted)
    monkeypatch.setattr(sitting_mod, "TikTokPoster", _TtFailed)
    monkeypatch.setattr(sitting_mod, "InstagramPoster", _IgUnsure)
    monkeypatch.setattr(sitting_mod, "post_allowed", lambda: True)
    monkeypatch.setattr(sitting_mod, "read_upload_notifications", lambda *a, **k: UploadStatus(active=False))
    monkeypatch.setattr(sitting_mod, "hold", lambda *a, **k: "released")
    monkeypatch.setattr(sitting_mod.time, "sleep", lambda _s: None)

    phone = _TrackingPhone(guard=fake_guard())
    j = Journal(tmp_path / "robot.db")
    s = Sitting.from_json(
        {
            "proto": 1,
            "job_id": "j-stop",
            "brand": "g2g",
            "user": 0,
            "posts": [
                {"upload_id": "u-yt", "platform": "youtube", "video": str(tmp_path / "a.mp4")},
                {"upload_id": "u-tt", "platform": "tiktok", "video": str(tmp_path / "b.mp4")},
                {"upload_id": "u-ig", "platform": "instagram", "video": str(tmp_path / "c.mp4")},
            ],
        }
    )
    events: list[dict] = []
    sitting_mod.run(s, phone, FakeScreen([]), j, None, events.append)
    j.close()

    assert (YOUTUBE, 0) in stopped
    assert (TIKTOK_TRILL, 0) in stopped
    assert (INSTAGRAM, 0) not in stopped  # UNSURE must NEVER be force-stopped!


def test_g2g_finally_never_force_stops_unsure_app(tmp_path: Path, monkeypatch) -> None:
    from robotapp import g2g as g2g_mod

    stopped: list[tuple[str, int]] = []

    class _TrackingPhone(FakePhone):
        def force_stop(self, package: str, user: int = 0) -> str:
            stopped.append((package, user))
            return super().force_stop(package, user)

    monkeypatch.setattr(g2g_mod.leakcheck, "check_g2g", lambda *a, **k: SimpleNamespace(ok=True, as_dict=lambda: {"ok": True}))
    monkeypatch.setattr(
        g2g_mod.sitting_module,
        "run",
        lambda *a, **k: [
            PostResult("u-yt", "youtube", POSTED, url="https://youtube.com/shorts/ok1"),
            PostResult("u-tt", "tiktok", UNSURE, reason="upload in flight"),
        ],
    )

    phone = _TrackingPhone(guard=fake_guard())
    j = Journal(tmp_path / "robot.db")
    s = Sitting.from_json({"proto": 1, "job_id": "g2g-1", "brand": "g2g", "user": 0, "posts": []})
    events: list[dict] = []
    G2GSitting(phone, FakeScreen([]), j, None, emit=events.append).run(s)
    j.close()

    assert (YOUTUBE, 0) in stopped
    assert (TIKTOK_TRILL, 0) not in stopped


# ==============================================================================
# Issue 3: TikTok LIVE auto-escape + engage screen_stuck + YT channel exit
# ==============================================================================
def test_engage_auto_escapes_tiktok_live_room_and_live_preview(monkeypatch) -> None:
    assert engage_mod.is_live_overlay_text("LIVE 1.2K viewers Say something...") == "live_room"
    assert engage_mod.is_live_overlay_text("LIVE Explore Add comment") == "live_room"
    assert engage_mod.is_live_overlay_text("Tap to watch LIVE") == "live_preview"
    assert engage_mod.is_live_overlay_text("Creator LIVE now") == "live_preview"
    assert engage_mod.is_live_overlay_text("funny airport clip #travel") == ""
    assert engage_mod.is_live_overlay_text(
        "Add comment... Follow hololive production Original sound by hololive production"
    ) == ""
    assert engage_mod.is_live_overlay_text("hololive video Add comment... 12 views") == ""

    wib = timezone(timedelta(hours=7))
    now = [0.0]
    clock = SimpleNamespace(
        monotonic=lambda: now[0],
        sleep=lambda s: now.__setitem__(0, now[0] + max(0.0, float(s))),
    )
    monkeypatch.setattr(engage_mod, "time", clock)
    monkeypatch.setattr(engage_mod, "datetime", SimpleNamespace(now=lambda tz=None: datetime(2026, 12, 10, 7, 30, tzinfo=wib)))

    frames = iter(
        [
            (0x1111, "live say something", "live_room", False),
            (0x2222, "normal video one #funny", "", False),  # after Back inside escape_tiktok_live_if_needed
            (0x2222, "normal video one #funny", "", False),  # re-probe in engage loop
            (0x3333, "tap to watch live", "live_preview", False),
            (0x4444, "normal video two #clips", "", False),
            (0x5555, "normal video three #cats", "", False),
            (0x6666, "normal video four #dogs", "", False),
        ]
    )

    def _probe():
        try:
            return next(frames)
        except StopIteration:
            return (0x7777 + int(now[0]), f"video {int(now[0])} #feed", "", False)

    phone = FakePhone(guard=fake_guard())
    stats = engage_mod.engage_detailed(
        phone,
        minutes=(0.6, 0.6),
        human=Humanizer(seed=11),
        screen_probe=_probe,
        platform="tiktok",
        package=TIKTOK_TRILL,
    )
    assert stats.live_escapes >= 2
    assert stats.stopped_reason != "screen_stuck"
    assert any("KEYCODE_BACK" in c for c in phone.commands)


def test_engage_static_chrome_words_do_not_false_trigger_screen_stuck() -> None:
    # Different video content dhash + static bottom-bar chrome words -> NOT stuck.
    fp1 = (0x0000000000000000, "home shorts subscribe you")
    fp2 = (0xFFFFFFFFFFFFFFFF, "home shorts subscribe you")
    assert engage_mod._fingerprints_same(fp1, fp2) is False

    # Same distinctive caption/creator text on a looping video -> IS stuck.
    loop1 = (0x0000000000000000, "@speedtravelfan craziest airport landing ever")
    loop2 = (0xFFFFFFFFFFFFFFFF, "@speedtravelfan craziest airport landing ever")
    assert engage_mod._fingerprints_same(loop1, loop2) is True


def test_youtube_back_to_feed_leaves_channel_shorts_grid(tmp_path: Path, monkeypatch) -> None:
    from robotapp.post import youtube as yt_mod

    monkeypatch.setattr(yt_mod.time, "sleep", lambda _s: None)
    channel_shorts = [
        _el("Speed Travel Fan", bounds=(40, 200, 700, 280)),
        _el("4 subscribers, 6 videos", bounds=(40, 290, 700, 340)),
        _el("Drafts", bounds=(40, 620, 340, 900)),
        _el("Home", desc="Home", bounds=(0, 2316, 270, 2460), clickable=True),
        _el("Shorts", desc="Shorts", bounds=(270, 2316, 540, 2460), clickable=True),
        _el("", desc="Create", bounds=(540, 2316, 810, 2460), clickable=True),
        _el("You", desc="You", bounds=(810, 2316, 1080, 2460), clickable=True),
    ]
    shorts_feed = [
        _el("Shorts", bounds=(40, 120, 300, 180)),
        _el("Subscribe", bounds=(650, 1800, 950, 1900)),
        _el("Home", desc="Home", bounds=(0, 2316, 270, 2460), clickable=True),
        _el("Shorts", desc="Shorts", bounds=(270, 2316, 540, 2460), clickable=True),
    ]
    assert YouTubePoster._on_channel_or_you_page(channel_shorts) is True
    assert YouTubePoster._on_channel_or_you_page(shorts_feed) is False

    state = {"on_feed": False}
    taps: list[str] = []

    class _ChanScreen(FakeScreen):
        def size(self):
            return (1080, 2460)

        def elements(self):
            return shorts_feed if state["on_feed"] else channel_shorts

        def tap(self, element: Element):
            lbl = element.desc or element.text
            taps.append(lbl)
            if lbl == "Shorts":
                state["on_feed"] = True

    j = Journal(tmp_path / "robot.db")
    yt = YouTubePoster(FakePhone(guard=fake_guard()), _ChanScreen([]), j, "j1")
    yt._back_to_feed()
    j.close()
    assert state["on_feed"] is True
    assert taps == ["Shorts"]


def test_tiktok_warmup_live_classification_does_not_flag_normal_videos() -> None:
    normal = [_el("For You"), _el("@creator"), _el("cooking pasta #fyp")]
    live_room = [_el("LIVE"), _el("Say something..."), _el("Explore")]
    live_preview = [_el("For You"), _el("Tap to watch LIVE")]
    assert TikTokWarmup._is_ad_or_live(normal) is False
    assert TikTokWarmup._on_foryou(normal) is True
    assert TikTokWarmup._is_ad_or_live(live_room) is True
    assert TikTokWarmup._on_foryou(live_room) is False
    assert TikTokWarmup._is_ad_or_live(live_preview) is True


# ==============================================================================
# Issue 4: Non-target ANR Close app + U2Screen & poster focus self-heal
# ==============================================================================
def test_anr_popups_close_non_target_app_and_wait_for_target_apps(caplog) -> None:
    # Background non-target app ANR (even when YouTube logo is visible in background window) -> Close app!
    bg_anr = [
        _el(desc="YouTube", bounds=(0, 80, 200, 160)),
        _el("Google Play services isn't responding"),
        _el("Close app", clickable=True),
        _el("Wait", clickable=True),
    ]
    sc_bg = FakeScreen(bg_anr)
    with caplog.at_level(logging.WARNING):
        done = popups.auto_dismiss_system_popup(sc_bg, bg_anr, sleep=lambda _s: None)
    assert done == "android_bg_anr: close app"
    assert sc_bg.taps == ["Close app"]
    assert "google play services isn't responding" in caplog.text.lower()

    # Target apps & system processes -> still Wait (never kill uploads or VPN).
    for title in (
        "TikTok isn't responding",
        "YouTube isn't responding",
        "Instagram isn't responding",
        "sing-box isn't responding",
        "Process system isn't responding",
    ):
        seen = [_el(title), _el("Close app", clickable=True), _el("Wait", clickable=True)]
        sc = FakeScreen(seen)
        assert popups.auto_dismiss_system_popup(sc, seen, sleep=lambda _s: None) == "android_anr: wait"
        assert sc.taps == ["Wait"]


def test_u2screen_set_text_and_clear_field_self_heal_after_anr(monkeypatch) -> None:
    monkeypatch.setattr(ui, "time", SimpleNamespace(monotonic=lambda: 0.0, sleep=lambda _s: None))
    monkeypatch.setattr(popups.time, "sleep", lambda _s: None)

    anr_xml = (
        "<hierarchy>"
        "<node text=\"Google Play services isn't responding\" content-desc=\"\" resource-id=\"\" bounds=\"[50,800][1000,950]\" enabled=\"true\" clickable=\"false\" />"
        "<node text=\"Close app\" content-desc=\"\" resource-id=\"\" bounds=\"[100,1000][450,1120]\" enabled=\"true\" clickable=\"true\" />"
        "<node text=\"Wait\" content-desc=\"\" resource-id=\"\" bounds=\"[550,1000][900,1120]\" enabled=\"true\" clickable=\"true\" />"
        "</hierarchy>"
    )
    clean_xml = (
        "<hierarchy>"
        "<node text=\"Caption your Short\" content-desc=\"\" resource-id=\"\" bounds=\"[100,400][980,560]\" enabled=\"true\" clickable=\"true\" />"
        "</hierarchy>"
    )

    state = {"anr_up": True, "typed": "", "clicks": []}

    class _UiObjectNotFoundError(Exception):
        pass

    class _Field:
        def __init__(self, kw):
            self.kw = kw

        @property
        def exists(self) -> bool:
            if state["anr_up"]:
                return False
            return self.kw.get("className") == "android.widget.EditText" or bool(state["clicks"])

        @property
        def info(self) -> dict:
            return {"visibleBounds": {"left": 100, "top": 400, "right": 980, "bottom": 560}, "focused": bool(state["clicks"])}

        def clear_text(self) -> None:
            if state["anr_up"]:
                raise _UiObjectNotFoundError("Selector [focused=True]")
            state["typed"] = ""

        def set_text(self, value: str) -> None:
            if state["anr_up"]:
                raise _UiObjectNotFoundError("Selector [focused=True]")
            state["typed"] = value

    class _FakeDevice:
        def __call__(self, **kw):
            return _Field(kw)

        def window_size(self):
            return (1080, 2460)

        def dump_hierarchy(self):
            return anr_xml if state["anr_up"] else clean_xml

        def click(self, x: int, y: int) -> None:
            state["clicks"].append((x, y))
            # Tapping "Close app" (y ~ 1060) clears the ANR popup.
            if 980 <= y <= 1140:
                state["anr_up"] = False

        def send_keys(self, text: str) -> None:
            raise _UiObjectNotFoundError("Selector [focused=True]")

        def set_input_ime(self, _enable: bool) -> None:
            pass

    scr = U2Screen(_FakeDevice(), guard=fake_guard(), serial="192.168.1.52:5555")
    scr.human = Humanizer(seed=7)
    scr.human.typo_probability = 0.0
    scr.set_text("Speed Short Title")
    assert state["anr_up"] is False
    assert state["typed"] == "Speed Short Title"

    # When NO EditText exists at all and send_keys raises UiObjectNotFoundError -> FocusLostError.
    class _DeadFocusDevice(_FakeDevice):
        def dump_hierarchy(self):
            return "<hierarchy><node text=\"Other\" bounds=\"[0,0][100,100]\" enabled=\"true\" clickable=\"false\"/></hierarchy>"

        def __call__(self, **kw):
            obj = _Field(kw)
            state["anr_up"] = True
            return obj

    dead_scr = U2Screen(_DeadFocusDevice(), guard=fake_guard(), serial="192.168.1.52:5555")
    with pytest.raises(FocusLostError):
        dead_scr.set_text("hello")
    with pytest.raises(FocusLostError):
        dead_scr.clear_field()


def test_all_three_posters_retap_field_on_focus_lost_error(tmp_path: Path, monkeypatch) -> None:
    from robotapp.post import instagram as ig_mod, tiktok as tt_mod, youtube as yt_mod

    monkeypatch.setattr(yt_mod.time, "sleep", lambda _s: None)
    monkeypatch.setattr(ig_mod.time, "sleep", lambda _s: None)
    monkeypatch.setattr(tt_mod.time, "sleep", lambda _s: None)

    class _FlakyFocusScreen(FakeScreen):
        def __init__(self, els: list[Element]) -> None:
            super().__init__(els)
            self.set_calls = 0

        def set_text(self, text: str) -> None:
            self.set_calls += 1
            if self.set_calls == 1:
                raise FocusLostError("Selector [focused=True]")
            super().set_text(text)

    phone = FakePhone(guard=fake_guard())
    j = Journal(tmp_path / "robot.db")
    try:
        # YouTube _write_title
        yt_scr = _FlakyFocusScreen([_el("Caption your Short", clickable=True), _el("Upload Short")])
        yt = YouTubePoster(phone, yt_scr, j, "j1")
        yt._write_title(PostSpec("u1", "youtube", Path("x.mp4"), 30.0, title="Speed Airport Moment #shorts"))
        assert yt_scr.set_calls == 2
        assert yt_scr.taps.count("Caption your Short") >= 2

        # Instagram _write_caption
        ig_scr = _FlakyFocusScreen([_el("Write a caption", clickable=True), _el("Share")])
        ig = InstagramPoster(phone, ig_scr, j, "j1")
        ig._write_caption(PostSpec("u2", "instagram", Path("x.mp4"), 30.0, caption="Great reel clip #funny"))
        assert ig_scr.set_calls == 2
        assert ig_scr.taps.count("Write a caption") >= 2

        # TikTok _write_caption
        tt_scr = _FlakyFocusScreen([_el("Add description", clickable=True), _el("Post")])
        tt = TikTokPoster(phone, tt_scr, j, "j1")
        tt._write_caption(PostSpec("u3", "tiktok", Path("x.mp4"), 30.0, caption="Great tiktok clip #fyp"))
        assert tt_scr.set_calls == 2
        assert tt_scr.taps.count("Add description") >= 2
    finally:
        j.close()


# ==============================================================================
# Issue 5: Instagram post-share Reel viewer + Timmy IG views reader
# ==============================================================================
def test_instagram_read_link_handles_post_share_reel_viewer_and_unicode_ellipsis(tmp_path: Path, monkeypatch) -> None:
    from robotapp.post import instagram as ig_mod

    monkeypatch.setattr(ig_mod.time, "sleep", lambda _s: None)
    monkeypatch.setattr(ui.time, "sleep", lambda _s: None)

    # Exact screen observed on 2026-12-10 06:45:32: Boost reel, Back, Home, Unicode '…', NO Profile tab.
    reel_viewer = [
        _el("", desc="Back", bounds=(0, 80, 140, 200), clickable=True),
        _el("Boost reel", bounds=(100, 1900, 500, 2020), clickable=True),
        _el("Comment", bounds=(900, 1500, 1050, 1620), clickable=True),
        _el("\u2026", desc="\u2026", bounds=(900, 1750, 1050, 1870), clickable=True),
        _el("Home", desc="Home", bounds=(0, 2200, 216, 2340), clickable=True),
    ]
    share_sheet = [
        _el("Share to"),
        _el("Copy link", bounds=(100, 1800, 900, 1900), clickable=True),
    ]
    home_screen = [
        _el("For you"),
        _el("Profile", desc="Profile", bounds=(864, 2200, 1080, 2340), clickable=True),
    ]

    state = {"cur": "viewer"}
    taps: list[str] = []

    class _ViewerScreen(FakeScreen):
        def size(self):
            return (1080, 2400)

        def elements(self):
            if state["cur"] == "viewer":
                return reel_viewer
            if state["cur"] == "sheet":
                return share_sheet
            return home_screen

        def tap(self, element: Element):
            lbl = element.text or element.desc
            taps.append(lbl)
            if lbl == "\u2026":
                state["cur"] = "sheet"
            elif lbl == "Copy link":
                state["cur"] = "viewer"
            elif lbl in ("Home", "Back"):
                state["cur"] = "home"

        def clipboard(self):
            # Empty until "Copy link" is tapped, like a real phone (the stale-link guard reads it before the tap).
            return "https://www.instagram.com/reel/D12345AbCdE/" if "Copy link" in taps else None

    j = Journal(tmp_path / "robot.db")
    ig = InstagramPoster(FakePhone(guard=fake_guard()), _ViewerScreen([]), j, "j1", user=11)
    assert ig._is_own_reel_viewer(reel_viewer) is True
    url = ig._read_link()
    assert url == "https://www.instagram.com/reel/D12345AbCdE/"
    assert "\u2026" in taps and "Copy link" in taps

    # Also verify _back_to_feed exits the own-Reel viewer cleanly.
    state["cur"] = "viewer"
    ig._back_to_feed()
    assert state["cur"] == "home"
    j.close()


def test_views_instagram_handles_bloks_spinner_and_scrolls_past_discover_people(monkeypatch) -> None:
    monkeypatch.setattr(views_mod.time, "sleep", lambda _s: None)
    monkeypatch.setattr(ui.time, "sleep", lambda _s: None)

    class _Phone:
        serial = "192.168.1.52:5555"

        def start_app(self, pkg, user=0):
            return ""

        def shell(self, cmd, timeout=60):
            return ""

    # Header metric resource-ids and bottom-bar badges must never be read as Reel views.
    bad_els = [
        _el("99", rid="com.instagram.android:id/profile_header_followers_stacked_widget", bounds=(300, 900, 500, 960)),
        _el("5", rid="com.instagram.android:id/tab_badge", bounds=(900, 2240, 960, 2290)),
        _el("142", bounds=(40, 1750, 180, 1810)),
    ]
    assert views_mod._numbers_on_tiles(bad_els, 2460) == [142]

    state = {"phase": "spinner", "polls": 0, "scrolled": False}
    cont_as = _el("Continue as timmyclips92", bounds=(100, 1400, 980, 1520), clickable=True)
    profile_tab = _el("", desc="timmyclips92", rid="com.instagram.android:id/profile_tab", bounds=(864, 2200, 1080, 2340), clickable=True)
    reels_tab = _el("", desc="Reels", bounds=(360, 1600, 720, 1740), clickable=True)

    class _TimmyScreen:
        def size(self):
            return (1080, 2460)

        def elements(self):
            if state["phase"] == "spinner":
                state["polls"] += 1
                if state["polls"] == 1:
                    # Bloks spinner: chooser markers present, Continue not rendered yet.
                    return [_el("timmyclips92"), _el("Use another profile"), _el("Create new account")]
                return [_el("timmyclips92"), cont_as, _el("Use another profile")]
            if state["phase"] == "home":
                return [_el("For you"), profile_tab]
            if state["phase"] == "profile":
                return [_el("Edit profile"), _el("Posts"), _el("Discover people"), reels_tab, profile_tab]
            if not state["scrolled"]:
                # Discover people carousel pushed Row 1 play count below the viewport until scrolled.
                return [_el("Edit profile"), _el("Discover people"), reels_tab]
            return [_el("Edit profile"), reels_tab, _el("142", bounds=(30, 1650, 180, 1710))]

        def tap(self, el: Element):
            if el is cont_as:
                state["phase"] = "home"
            elif el is profile_tab:
                state["phase"] = "profile"
            elif el is reels_tab:
                state["phase"] = "reels"

        def drag(self, x1: int, y1: int, x2: int, y2: int, steps: int = 20):
            state["scrolled"] = True

    got = views_mod.read_views(_Phone(), _TimmyScreen(), "instagram", 12)
    assert got == 142
    assert state["scrolled"] is True


# ==============================================================================
# Issue 6: leave_space retries stop-user & verifies zero running secondary users
# ==============================================================================
def test_leave_space_retries_stop_user_and_fails_if_secondary_remains_running(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(cli.time, "sleep", lambda _s: None)

    # Case A: Space 10 stays running after first stop_user, then stops on retry -> returns True.
    stop_calls = [0]

    class _StickyThenStopsPhone(FakePhone):
        def stop_user(self, user_id: int) -> str:
            stop_calls[0] += 1
            if stop_calls[0] >= 2:
                return super().stop_user(user_id)
            self.commands.append(f"am stop-user -f {user_id}")
            return ""

    phone_ok = _StickyThenStopsPhone(guard=fake_guard())
    phone_ok.start_user(10)
    phone_ok.switch_user(0)
    assert cli.leave_space(phone_ok) is True
    assert stop_calls[0] >= 2
    assert cli._running_secondary_users(phone_ok) == []

    # Case B: Space 10 refuses to stop even though current_user == 0 -> leave_space False & cmd_leave_space non-zero.
    class _StubbornPhone(FakePhone):
        def stop_user(self, user_id: int) -> str:
            self.commands.append(f"am stop-user -f {user_id}")
            return ""  # leaves "running" intact in user_rows

    stubborn = _StubbornPhone(guard=fake_guard())
    stubborn.start_user(10)
    stubborn.switch_user(0)
    assert cli.leave_space(stubborn) is False

    emitted: list[dict] = []
    monkeypatch.setattr(cli.Settings, "load", classmethod(lambda cls: cls(data_dir=tmp_path)))
    monkeypatch.setattr(cli, "PhoneLock", lambda *a, **k: type("_L", (), {"acquire": lambda s, wait_s=60: None, "release": lambda s: True})())
    monkeypatch.setattr(cli, "build", lambda args, settings, mode="post": (stubborn, settings))
    monkeypatch.setattr(cli, "emit", emitted.append)
    rc = cli.main(["--fake", "leave-space"])
    assert rc == cli.EXIT_ERROR
    assert any(ev.get("t") == "leave_space" and ev.get("running_secondary") == [10] and ev.get("ok") is False for ev in emitted)


# ==============================================================================
# Issue 7: Drop deprecated Android 13 CLOSE_SYSTEM_DIALOGS 20 s timeout
# ==============================================================================
def test_adb_close_system_dialogs_never_sends_deprecated_broadcast(monkeypatch) -> None:
    phone = AdbPhone(Path("adb"), "192.168.1.52:5555", guard=fake_guard())
    focuses = [
        "mCurrentFocus=Window{111 u11 NotificationShade}",
        "mCurrentFocus=Window{222 u11 Application Error: com.transsion.XOSLauncher}",
        "mCurrentFocus=Window{333 u11 com.google.android.youtube/MainActivity}",
    ]
    cmds: list[str] = []
    monkeypatch.setattr(phone, "focused_window", lambda: focuses.pop(0) if focuses else "mCurrentFocus=Window{333 u11 com.google.android.youtube/MainActivity}")
    monkeypatch.setattr(phone, "current_user", lambda: 11)
    monkeypatch.setattr(phone, "shell", lambda cmd, timeout=60: cmds.append(cmd) or "")
    monkeypatch.setattr("robotapp.adb.time.sleep", lambda _s: None)

    closed = phone.close_system_dialogs()
    assert "NotificationShade" in closed and "Application Error" in closed
    assert not any("CLOSE_SYSTEM_DIALOGS" in c for c in cmds)
    assert "cmd statusbar collapse" in cmds
    assert f"am force-stop --user 11 {XOS_LAUNCHER_PACKAGE}" in cmds
    assert "input keyevent KEYCODE_BACK" in cmds

    # Owner user (User 0) must NEVER have XOS Launcher force-stopped (RT-065 hard safety boundary).
    cmds.clear()
    owner_focuses = [
        "mCurrentFocus=Window{222 u0 Application Error: com.transsion.XOSLauncher}",
        "mCurrentFocus=Window{333 u0 com.google.android.youtube/MainActivity}",
    ]
    monkeypatch.setattr(phone, "focused_window", lambda: owner_focuses.pop(0) if owner_focuses else "")
    monkeypatch.setattr(phone, "current_user", lambda: 0)
    phone.close_system_dialogs()
    assert not any("am force-stop --user 0" in c for c in cmds)
    assert "input keyevent KEYCODE_BACK" in cmds

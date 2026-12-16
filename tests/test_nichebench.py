"""Benchmark evidence and probe guard tests. All phone operations use fakes."""

import json
import subprocess
import sys
from contextlib import nullcontext
from dataclasses import replace
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from robotapp.ui import Element
from robotapp.warmup import nichebench as bench
from robotapp.warmup.base import SessionCutoff
from robotapp.warmup.replay_screen import (
    WARMUP_SEARCH_FIXTURES, ReplayPhone, SimClock, XmlReplayScreen, build_vtubers_spec, load_xml_elements,
)
from robotapp.warmup.seed_steer import pick_seed_targets


@pytest.mark.parametrize("strict, status", [(False, 0), (True, 1)])
def test_cli_exit_reports_failed_replays(tmp_path, strict, status):
    args = [sys.executable, str(bench.ROOT / "tools/nichebench.py"), "--app", "yt",
            "--s11-dir", str(tmp_path / "missing-captures"), "--sample-feed", "0", "--json"]
    if strict:
        args.append("--strict")
    run = subprocess.run(args, cwd=bench.ROOT, capture_output=True, encoding="utf-8", timeout=45)
    assert run.returncode == status, run.stderr
    report = json.loads(run.stdout)
    assert report["mode"] == "offline"
    assert report["s11_selected"] == 8
    assert all(case["reason"] == "capture directory missing" for case in report["cases"][:8])


@pytest.mark.parametrize("id_key", ["resource_id", "id"])
def test_load_json_dump_supports_both_capture_schemas(tmp_path, id_key):
    path = tmp_path / "screen.json"
    path.write_text(json.dumps([
        {id_key: "app:id/nice", "text": "Name", "bounds": [2, 3, 42, 30], "selected": True},
    ]))
    assert bench.load_dump(path) == [Element(text="Name", resource_id="app:id/nice", bounds=(2, 3, 42, 30), selected=True)]


def test_load_xml_and_distinguish_other_json_from_ui(tmp_path):
    path = tmp_path / "screen.xml"
    path.write_text('<hierarchy><node text="Title" resource-id="app:id/title" bounds="[0,0][20,30]" /></hierarchy>')
    assert bench.load_dump(path)[0].resource_id == "app:id/title"
    assert bench.load_dump(path)[0].bounds == (0, 0, 20, 30)
    path = tmp_path / "result.json"
    path.write_text('[{"id": "item1", "text": "A metadata report"}]')
    assert bench.load_dump(path) is None
    path.write_text('[{"bounds": [1, 2]}]')
    with pytest.raises(ValueError, match="invalid bounds"):
        bench.load_dump(path)


def test_frame_audit_lists_consumed_and_unused_sources(tmp_path):
    folder = tmp_path / "ig-seed-s11b"
    folder.mkdir()
    frame = [{"id": "app:id/unknown", "bounds": [0, 0, 20, 30]}]
    for name in ("pre-guard-mismatch", "unused"):
        (folder / f"{name}.json").write_text(json.dumps(frame))
    result = bench.run_capture(folder, "instagram", sample_feed=20)
    frames = result.checkpoints["frames"]
    assert set(frames) == {"pre-guard-mismatch", "unused"}
    assert frames["pre-guard-mismatch"]["reads"] > 0
    assert frames["unused"] == {"source": "ig-seed-s11b/unused.json", "nodes": 1, "reads": 0}
    assert not result.passed


def test_feed_excludes_ads_duplicates_and_placeholders():
    result = bench.CaseResult("sample", "instagram", "feed")
    bench.score_feed(result, [
        {"id": "reel-1", "text": "hololive clips"},
        {"id": "reel-1", "text": "hololive clips"},
        {"id": "reel-2", "text": "Paid partnership with hololive"},
        {"id": "reel-3", "text": "hololive clips", "ad": True},
        {"id": "reel-4", "text": "Home Reels Message"},
        {"id": "reel-5", "text": "Loading…"},
        {"id": "reel-6", "text": ""},
        {"id": "reel-7", "text": "A real caption outside the niche"},
    ], 20)
    assert (result.feed_hits, result.feed_total) == (1, 2)


def test_tiktok_playback_requires_authentic_player_and_real_metadata():
    worker = SimpleNamespace(spec=SimpleNamespace(platform="tiktok"), screen=XmlReplayScreen("tiktok", clock=SimClock()))
    worker._extract_meta = bench.TikTokWarmup._extract_meta.__get__(worker)
    playing = load_xml_elements(WARMUP_SEARCH_FIXTURES / "tt_foryou.xml")
    profile = load_xml_elements(WARMUP_SEARCH_FIXTURES / "tt_creator_profile_hololive_1.xml")
    identity = bench.playback_identity(worker, playing, long_form=False)
    assert identity and all(identity)
    assert bench.playback_identity(worker, profile, long_form=False) is None
    assert bench.playback_identity(worker, [Element(desc="Pause video")], long_form=False) is None
    for label in ("Sponsored", "LIVE", "Photo mode"):
        assert bench.playback_identity(worker, playing + [Element(desc=label)], long_form=False) is None
    for metadata in (("", "hololive clip"), ("creator", "Loading…"), ("creator", "@creator")):
        worker._extract_meta = lambda _els: metadata
        assert bench.playback_identity(worker, playing, long_form=False) is None


def test_instagram_playback_accepts_authentic_infinix_reel():
    relative = f"{bench.S11_NAME}/ig-feed-s11d/read-002.json"
    candidates = [data / relative for data in (bench.ROOT / "data", bench.SHARED_DATA)]
    path = next((path for path in candidates if path.is_file()), None)
    if path is None:
        pytest.skip("S11 Instagram capture unavailable")
    playing = bench.load_dump(path)
    assert playing
    worker = SimpleNamespace(spec=SimpleNamespace(platform="instagram"))
    identity = bench.playback_identity(worker, playing, long_form=False)
    assert identity and all(identity)
    for chrome in (
        Element(text="Paid partnership"),
        Element(desc="Instagram Home Feed"),
        Element(resource_id="com.instagram.android:id/profile_tab_icon_view"),
    ):
        assert bench.playback_identity(worker, playing + [chrome], long_form=False) is None
    assert bench.playback_identity(worker, [Element(desc="Reel by creator. Double tap to play or pause.")],
                                   long_form=False) is None
    # The caption belongs to a child of the caption component with no resource ID.
    caption = next(e for e in playing if e.says(identity[1]))
    author_only = [replace(e, text=identity[0], desc="") if e is caption else e for e in playing]
    assert bench.playback_identity(worker, author_only, long_form=False) is None


@pytest.mark.parametrize("name", [name for name, scenario in bench.REPLAY_SCENARIOS.items()
                                 if scenario["app"] in {"tiktok", "youtube"}])
def test_legacy_tiktok_and_youtube_have_verified_watches(name):
    result = bench.run_legacy(name, sample_feed=0)
    assert result.passed, (result.reason, result.wrong_profiles, result.verified_seeds)
    assert result.verified_seeds >= 3
    assert result.niche_watch_s > 0


def test_seed_scoring_requires_exact_profile_and_three_distinct_full_watches():
    app = "tiktok"
    handle = pick_seed_targets("vtubers", app)[0].handle
    screen = SimpleNamespace(elements=lambda: [])
    driver = SimpleNamespace(emit=lambda _ev: None, watch_slice_loop=lambda seconds: seconds,
                             item=None, end_item=lambda: None, items_log=[{"kind": "niche", "watched_s": 60}])
    caption = ""
    worker = SimpleNamespace(spec=SimpleNamespace(platform=app), screen=screen, driver=driver,
                             _extract_meta=lambda _els: (handle, caption))
    watch = bench.WatchEvidence(worker)
    driver.emit({"t": "search", "ok": True})
    driver.emit({"t": "seed_profile", "ok": True, "expected": handle, "actual": handle})

    def record(title, *, full=True, playing=True):
        nonlocal caption
        caption = title
        screen.elements = lambda: [Element(desc="Pause video" if playing else "Play video"),
                                   Element(desc="Like video. 500 likes")]
        driver.watch_slice_loop(4)
        driver.emit({"t": "seed_watch", "handle": handle, "full_watch": full})

    for _ in range(3):
        record("hololive first")
    record("Hololive  first")
    record("hololive second", full=False)
    record("hololive third", playing=False)
    record("Loading…")
    result = bench.CaseResult("probe", app, "seed")
    watch.score(result)
    assert result.verified_seeds == 1
    assert not result.passed
    record("hololive second")
    record("hololive third")
    watch.score(result)
    assert result.verified_seeds == 3
    assert result.passed
    driver.emit({"t": "seed_profile", "ok": False, "expected": handle, "actual": f"{handle}fan"})
    watch.score(result)
    assert result.wrong_profiles == [f"{handle}fan"]
    assert not result.passed


def test_vpn_drop_count_collapses_duplicate_tracebacks():
    assert bench.count_vpn_drops("sfa_alive=false\nvpn_dropped\nVPN user 11 recovered\nvpn down\nvpn not ready") == 2
    assert bench.count_vpn_drops('{"sfa_alive": false}\n{"name": "vpn ok"}\nvpn_dropped') == 2


def test_guard_rejects_protected_and_unidentified_coordinates():
    nodes = [Element(text="Download", bounds=(0, 0, 50, 50)),
             Element(text="Follow", bounds=(50, 0, 100, 50)),
             Element(text="Profile", bounds=(0, 50, 50, 100))]
    taps = []
    raw = SimpleNamespace(elements=lambda **_kw: nodes, tap_xy=lambda x, y, **_kw: taps.append((x, y)),
                          human=SimpleNamespace(tap_point=lambda bounds: (bounds[0] + 1, bounds[1] + 1)))
    screen = bench.GuardedScreen(raw, lambda: None, lambda *_args, **_kw: None, allow_writes=True)
    for point in ((20, 20), (60, 20), (80, 80)):
        with pytest.raises(SessionCutoff, match="refused"):
            screen.tap_xy(*point)
    screen.tap(nodes[2])
    assert taps == [(1, 51)]
    screen.permit_write = lambda action: action == "follow"
    screen.tap_xy(60, 20)
    with pytest.raises(SessionCutoff, match="refused"):
        screen.tap_xy(20, 20)
    nodes[:] = [Element(text="Repost", bounds=(0, 0, 50, 50)),
                Element(resource_id="com.test:id/post_button", bounds=(50, 0, 100, 50), clickable=True)]
    for x in (20, 60):
        with pytest.raises(SessionCutoff, match="refused"):
            screen.tap_xy(x, 20)
    assert taps[-1] == (60, 20)


@pytest.mark.parametrize("field,focused,expect_enter", [("search_edit_text", "true", True),
                                                       ("search_edit_text", "false", False),
                                                       ("comment_field", "true", False)])
def test_probe_enter_requires_focused_search_control(field, focused, expect_enter):
    package = "com.google.android.youtube"
    xml = (f'<hierarchy><node resource-id="{package}:id/{field}" focused="{focused}" '
           'enabled="true"/></hierarchy>')
    screen = SimpleNamespace(elements=lambda: [Element(text="Search")], dump_xml=lambda: xml)
    commands = []
    phone = SimpleNamespace(shell=lambda command, **_kw: commands.append(command))
    driver = bench.ProbeDriver(build_vtubers_spec("youtube"), phone, screen, lambda _ev: None,
                               verify=lambda: None)
    driver.app_package = package
    if expect_enter:
        driver.submit_search()
        assert commands == ["input keyevent 66"]
    else:
        with pytest.raises(SessionCutoff, match="search field is not focused"):
            driver.submit_search()
        assert commands == []


@pytest.mark.parametrize("app, threshold", [("instagram", 0.70), ("tiktok", 0.80), ("youtube", 0.75)])
def test_probe_write_cap_and_production_watch_threshold(app, threshold):
    clock = SimClock()
    spec = build_vtubers_spec(app)
    phone = ReplayPhone(app, clock)
    driver = bench.ProbeDriver(spec, phone, SimpleNamespace(), lambda _ev: None, verify=lambda: None, allow_writes=True)
    driver.begin_item("niche", est_len_s=100)
    driver.item["watched_s"] = 100
    assert not driver.can_write("like")  # Day 1 has a zero plan cap.
    driver._base_targets["likes"] = 1
    driver.item["watched_s"] = threshold * 100 - 1
    assert not driver.can_write("like")
    driver.item["watched_s"] += 1
    assert driver.can_write("like")
    driver.likes = 1
    assert not driver.can_write("like")


def test_cleanup_attempts_all_steps_after_errors(monkeypatch):
    calls = []
    active = [11]

    def fail():
        calls.append("detach")
        raise OSError("fake detach failed")

    phone = SimpleNamespace(guard=SimpleNamespace(cleanup=nullcontext), shell=lambda _: str(active[0]),
                            switch_user=lambda user: (calls.append(("switch", user)), active.__setitem__(0, user)),
                            stop_user=lambda user: calls.append(("stop", user)))
    monkeypatch.setattr(bench, "restore_screen_timeout", lambda _p, user, value: calls.append(("timeout", user, value)))
    monkeypatch.setattr(bench.timezone, "set_zone", lambda _p, zone: calls.append(("zone", zone)))
    events = []
    bench.cleanup_probe(phone, SimpleNamespace(detach=fail), True, "30000", True, events, lambda _s: None)
    assert calls == ["detach", ("timeout", 11, "30000"), ("switch", 0), ("stop", 11), ("zone", bench.timezone.JAKARTA)]
    assert events == [{"t": "cleanup_error", "action": "detach screen", "error": "OSError"}]


def test_probe_account_stops_on_wrong_exact_account():
    worker = SimpleNamespace(spec=SimpleNamespace(platform="youtube", account_handle="vtubersclips90"),
                             _read_you_channel_and_handle=lambda: ("VTubers Clips", "@vtubersclips90_extra"))
    with pytest.raises(SessionCutoff, match="exact vtubers"):
        bench.probe_account(worker)
    worker._read_you_channel_and_handle = lambda: ("VTubers Clips", "@VTubersClips90")
    assert bench.probe_account(worker) == "@VTubersClips90"

    returned = []
    tt_worker = SimpleNamespace(
        spec=SimpleNamespace(platform="tiktok", account_handle="vtubersclips70"),
        poster=SimpleNamespace(_handle=lambda expected="": "@vtubersclips70"),
        _return_to_foryou=lambda: returned.append("foryou"),
    )
    assert bench.probe_account(tt_worker) == "@vtubersclips70"
    assert returned == ["foryou"]


def test_feed_sampling_limits_positions_even_with_ads_and_repeats(monkeypatch):
    calls = []
    frames = iter([[Element(text="first")], [Element(desc="Sponsored")], [Element(text="first")]])
    driver = SimpleNamespace(check_environment=lambda: None, swipe_next_feed_item=lambda: calls.append("swipe"))
    gate = SimpleNamespace(driver=driver, platform="instagram", read=lambda: next(frames),
                           screen=SimpleNamespace(size=lambda: (100, 200)), tap=lambda *_args, **_kw: True)
    worker = SimpleNamespace(poster=SimpleNamespace(_back_to_feed=lambda: calls.append("open")))
    monkeypatch.setattr(bench, "PhoneGateReader", lambda _worker: gate)
    monkeypatch.setattr(bench, "reel_metadata", lambda els: ("hololive", els[0].text))
    result = bench.CaseResult("probe", "instagram", "seed")
    bench.sample_probe_feed(worker, result, 0)
    assert calls == []
    bench.sample_probe_feed(worker, result, 3)
    assert calls == ["open", "swipe", "swipe"]
    assert result.checkpoints["feed_positions_read"] == 3
    assert (result.feed_hits, result.feed_total) == (1, 1)
    with pytest.raises(ValueError, match="live feed limit"):
        bench.sample_probe_feed(worker, result, 21)


def test_probe_refuses_busy_hours_and_samsung():
    with pytest.raises(bench.OutsideWindow):
        bench.check_probe_window(datetime(2026, 12, 15, 5, 30, tzinfo=bench.WIB))
    with pytest.raises(RuntimeError, match="no connected"):
        bench.select_serial("usb device model:SM_A127F")
    assert bench.select_serial("usb device model:SM_A127F\nlan device model:Infinix_X6815D") == "lan"


def test_live_probe_vpn_stop_releases_lock_and_restores_phone(tmp_path, monkeypatch):
    trace = []
    active = [0]
    lock = SimpleNamespace(acquire=lambda **_kw: trace.append("lock"), release=lambda: trace.append("release"))

    def make_phone(_adb, _serial, guard, **_kw):
        def _shell(command: str, timeout: int = 60) -> str:
            if command == "am get-current-user":
                return str(active[0])
            if "/proc/meminfo" in command:
                return "MemTotal: 7938048 kB\nMemFree: 612352 kB\nMemAvailable: 3891200 kB\nSwapTotal: 3145724 kB\nSwapFree: 2621440 kB\n"
            if "/proc/loadavg" in command:
                return "1.85 1.42 1.18 2/1120 14820\n"
            return "30000"

        return SimpleNamespace(
            guard=guard,
            shell=_shell,
            switch_user=lambda user: (trace.append(("switch", user)), active.__setitem__(0, user)),
            stop_user=lambda user: trace.append(("stop", user)),
            battery=lambda: SimpleNamespace(temperature_c=40.0, level=90),
        )

    shared_dir = tmp_path / "shared_data"
    shared_dir.mkdir(parents=True, exist_ok=True)
    (shared_dir / "status.json").write_text(json.dumps({"state": "idle"}), encoding="utf-8")
    monkeypatch.setattr(bench, "SHARED_DATA", shared_dir)
    monkeypatch.setattr(bench, "WORKTREE_DATA", tmp_path / "wt_data")
    monkeypatch.setattr(bench, "PhoneLock", lambda **_kw: lock)
    monkeypatch.setattr(bench, "can_live_search", lambda *_args, **_kw: (True, ""))
    monkeypatch.setattr(bench, "discover_serial", lambda _adb: "fake")
    monkeypatch.setattr(bench, "AdbPhone", make_phone)
    monkeypatch.setattr(bench, "wake_screen_stealth", lambda *_args, **_kw: trace.append("wake"))
    monkeypatch.setattr(bench, "restore_screen_timeout", lambda _p, user, value: trace.append(("timeout", user, value)))
    monkeypatch.setattr(bench, "ensure_standby_active", lambda _p, user: trace.append(("standby", user)))
    monkeypatch.setattr(bench, "ensure_vpn",
                        lambda *_args, wait_s, **_kw: trace.append(("vpn startup", wait_s)) or False)
    monkeypatch.setattr(bench, "vpn_state", lambda _p, _user: {"up": True, "sfa_alive": False})
    monkeypatch.setattr(bench.timezone, "set_zone", lambda _p, zone: trace.append(("zone", zone)))
    monkeypatch.setattr(bench.U2Screen, "connect", lambda *_args, **_kw: pytest.fail("screen opened after VPN drop"))
    report = bench.run_live("instagram", minutes=3, sample_feed=2, label="fake", out_dir=tmp_path / "out",
                            allow_writes=False, now=lambda: datetime(2026, 12, 15, 4, tzinfo=bench.WIB))
    assert trace == ["lock", ("switch", 11), ("zone", bench.timezone.NEW_YORK), "wake",
                     ("standby", 11), ("vpn startup", 25.0),
                     ("timeout", 11, "30000"), ("switch", 0), ("stop", 11), ("zone", bench.timezone.JAKARTA), "release"]
    assert report["vpn_drops"] == 1
    assert not report["seed_ok"]
    assert report["cases"][0]["reason"] == "vpn_dropped"


def test_live_probe_opens_via_poster_and_budgets_remaining_time(tmp_path, monkeypatch):
    # Reproduces 2026-12-15 r1_ig: raw start_app returned while SFA / blank cold-start was visible.
    calls = []
    clock = [datetime(2026, 12, 15, 2, 20, tzinfo=bench.WIB)]
    active = [0]
    sfa_cold = [Element(resource_id="io.nekohasekai.sfa:id/action_bar_root"), Element(text="Home")]
    blank = [Element(resource_id="com.android.systemui:id/clock", text="2:20 PM")]
    home = [Element(text="Instagram"), Element(desc="Profile", bounds=(864, 2196, 1080, 2340), clickable=True)]
    frames = iter([sfa_cold, blank])
    opened = [False]

    def read_elements(*, force_ocr=False):
        return list(home) if opened[0] else next(frames, list(blank))

    raw_screen = SimpleNamespace(
        elements=read_elements,
        detach=lambda: calls.append("detach"),
        size=lambda: (1080, 2460),
    )

    def make_phone(_adb, _serial, guard, **_kw):
        def _shell(cmd: str, timeout: int = 60) -> str:
            if cmd == "am get-current-user":
                return str(active[0])
            if "/proc/meminfo" in cmd:
                return "MemTotal: 7938048 kB\nMemFree: 612352 kB\nMemAvailable: 3891200 kB\nSwapTotal: 3145724 kB\nSwapFree: 2621440 kB\n"
            if "/proc/loadavg" in cmd:
                return "1.85 1.42 1.18 2/1120 14820\n"
            return "30000"

        return SimpleNamespace(
            guard=guard,
            shell=_shell,
            switch_user=lambda user: active.__setitem__(0, user),
            stop_user=lambda _user: None,
            start_app=lambda *_args, **_kw: pytest.fail("run_live should open via worker.poster._open()"),
            battery=lambda: SimpleNamespace(temperature_c=36.0, level=90),
        )

    class FakeWorker:
        package = "com.instagram.android"

        def __init__(self, driver):
            self.driver = driver
            self.spec = driver.spec
            self.poster = SimpleNamespace(_open=self._open_app, _handle=self._read_handle, _back_to_feed=lambda: None)

        def _open_app(self):
            calls.append("poster_open")
            clock[0] += timedelta(seconds=35)
            opened[0] = True

        def _read_handle(self):
            calls.append("handle")
            assert opened[0]
            return "horalixscripts8"

        def _run_seed_phase(self):
            calls.append(("watch_target", self.spec.targets["watch_time_s"]))

    shared_dir = tmp_path / "shared_data"
    shared_dir.mkdir(parents=True, exist_ok=True)
    (shared_dir / "status.json").write_text(json.dumps({"state": "idle"}), encoding="utf-8")
    monkeypatch.setattr(bench, "SHARED_DATA", shared_dir)
    monkeypatch.setattr(bench, "WORKTREE_DATA", tmp_path / "wt_data")
    monkeypatch.setattr(bench, "PhoneLock", lambda **_kw: SimpleNamespace(acquire=lambda **_kw: None, release=lambda: True))
    monkeypatch.setattr(bench, "can_live_search", lambda *_args, **_kw: (True, ""))
    monkeypatch.setattr(bench, "discover_serial", lambda _adb: "0953925324001286")
    monkeypatch.setattr(bench, "AdbPhone", make_phone)
    monkeypatch.setattr(bench, "wake_screen_stealth", lambda *_args, **_kw: None)
    monkeypatch.setattr(bench, "restore_screen_timeout", lambda *_args, **_kw: None)
    monkeypatch.setattr(bench, "ensure_standby_active", lambda *_args, **_kw: None)
    monkeypatch.setattr(bench, "ensure_vpn", lambda *_args, **_kw: True)
    monkeypatch.setattr(bench, "vpn_state", lambda *_args, **_kw: {"up": True, "sfa_alive": True})
    monkeypatch.setattr(bench, "vpn_ready", lambda _st: True)
    monkeypatch.setattr(bench.timezone, "set_zone", lambda *_args, **_kw: None)
    monkeypatch.setattr(bench.U2Screen, "connect", lambda *_args, **_kw: raw_screen)
    monkeypatch.setitem(bench.RUNNERS, "instagram", FakeWorker)
    monkeypatch.setattr(bench, "sample_probe_feed", lambda *_args, **_kw: calls.append("sample_feed"))
    monkeypatch.setattr(bench, "default_ledger_path", lambda _p: tmp_path / "ledger.json")

    report = bench.run_live("instagram", minutes=6, sample_feed=20, label="r1_ig_fix", out_dir=tmp_path / "out",
                            allow_writes=False, now=lambda: clock[0], sleep=lambda _s: None)
    assert calls == ["poster_open", "handle", ("watch_target", 360 - 35 - 65), "sample_feed", "detach"]
    assert report["cases"][0]["reason"] == "fewer than three distinct verified seed watches"


def test_watch_evidence_handles_ig_collab_and_allowlisted_niche_credit(monkeypatch):
    monkeypatch.setattr(bench, "_allowed_seed_handles", lambda _p: {"plainseedcreator"})
    assert not bench.creators.is_niche("plainseedcreator Morning coffee routine", "vtubers")
    handle = "plainseedcreator"
    frames = [
        [
            Element(resource_id="com.instagram.android:id/clips_media_component",
                    desc="Reel by plainseedcreator. Double tap to play or pause."),
            Element(resource_id="com.instagram.android:id/clips_author_username", text=handle),
            Element(resource_id="com.instagram.android:id/clips_caption_text", text="Morning coffee routine"),
        ],
        [
            Element(resource_id="com.instagram.android:id/clips_media_component",
                    desc="Reel by braceyourselfgames. Double tap to play or pause."),
            Element(resource_id="com.instagram.android:id/clips_author_username",
                    text="braceyourselfgames and plainseedcreator"),
            Element(resource_id="com.instagram.android:id/clips_caption_text", text="Coffee with friends!"),
        ],
    ]
    current = [frames[0]]
    driver = SimpleNamespace(
        emit=lambda _ev: None,
        watch_slice_loop=lambda s: s,
        item=None,
        end_item=lambda: None,
        items_log=[{"kind": "niche", "watched_s": 68}],
    )
    worker = SimpleNamespace(
        spec=SimpleNamespace(platform="instagram"),
        screen=SimpleNamespace(elements=lambda: current[0]),
        driver=driver,
    )
    watch = bench.WatchEvidence(worker)
    driver.emit({"t": "search", "ok": True})
    driver.emit({"t": "seed_profile", "ok": True, "expected": handle, "actual": handle})
    for frame in frames:
        current[0] = frame
        driver.watch_slice_loop(34)
        driver.emit({"t": "seed_watch", "handle": handle, "full_watch": True})

    result = bench.CaseResult("ig_collab", "instagram", "seed")
    watch.score(result)
    assert result.verified_seeds == 2
    assert result.niche_watch_s == 68


def test_watch_evidence_handles_tt_display_name_and_post_time_without_unlisted_credit():
    handle = "suisei_hosimati_hololive"
    dname = "\u661f\u8857\u3059\u3044\u305b\u3044(\u672c\u7269)"
    current = [[]]
    driver = SimpleNamespace(
        emit=lambda _ev: None,
        watch_slice_loop=lambda s: s,
        item=None,
        end_item=lambda: None,
        items_log=[{"kind": "niche", "watched_s": 50}, {"kind": "off", "watched_s": 25}],
    )
    worker = SimpleNamespace(
        spec=SimpleNamespace(platform="tiktok"),
        screen=SimpleNamespace(elements=lambda: current[0]),
        driver=driver,
        _extract_meta=lambda els: (
            next((e.text for e in els if e.resource_id.endswith(":id/title")), ""),
            next((e.text for e in els if e.resource_id.endswith(":id/desc")), ""),
        ),
    )
    watch = bench.WatchEvidence(worker)
    driver.emit({"t": "search", "ok": True})
    driver.emit({"t": "seed_profile", "ok": True, "expected": handle, "actual": f"@{handle}", "display_name": dname})
    for post_time in ("· 15h ago", "· 1d ago"):
        current[0] = [
            Element(resource_id="com.zhiliaoapp.musically:id/long_press_layout", desc="Video"),
            Element(desc="Like video. 500 likes"),
            Element(resource_id="com.zhiliaoapp.musically:id/title", text=dname),
            Element(resource_id="com.zhiliaoapp.musically:id/desc", text="【Uncover the truth about Mike’s whereabouts! …"),
            Element(resource_id="com.zhiliaoapp.musically:id/tv_post_time", text=post_time),
        ]
        driver.watch_slice_loop(25)
        driver.emit({"t": "seed_watch", "handle": handle, "full_watch": True})

    # Unlisted handle must NEVER get allowlist niche_watch_s credit.
    driver.emit({"t": "seed_profile", "ok": True, "expected": "random_unlisted", "actual": "random_unlisted"})
    current[0] = [
        Element(resource_id="com.zhiliaoapp.musically:id/long_press_layout", desc="Video"),
        Element(desc="Like video. 500 likes"),
        Element(resource_id="com.zhiliaoapp.musically:id/title", text="random_unlisted"),
        Element(resource_id="com.zhiliaoapp.musically:id/desc", text="cooking vlog"),
    ]
    driver.watch_slice_loop(25)
    driver.emit({"t": "seed_watch", "handle": "random_unlisted", "full_watch": True})

    result = bench.CaseResult("tt_dname", "tiktok", "seed")
    watch.score(result)
    assert result.verified_seeds == 2
    assert result.niche_watch_s == 50
    assert "random_unlisted" in result.wrong_profiles


def test_playback_identity_unpacks_youtube_long_form_title_then_creator():
    worker = SimpleNamespace(
        spec=SimpleNamespace(platform="youtube"),
        _extract_watch_meta=lambda _els: ("Suisei Karaoke Stream", "Hoshimachi Suisei"),
    )
    els = [Element(resource_id="com.google.android.youtube:id/play_pause_button", desc="Pause video")]
    assert bench.playback_identity(worker, els, long_form=True) == ("hoshimachi suisei", "Suisei Karaoke Stream")


def test_select_serial_prefers_usb_then_5555_then_wifi():
    sam = "192.168.1.67:46501 device product:pa2qxxx model:SM_S936B device:pa2q"
    tls = "adb-0953925324001286-5g4Eab._adb-tls-connect._tcp device product:X6815D-GL model:Infinix_X6815D device:Infinix-X6815D"
    ephem = "192.168.1.52:36065 device product:X6815D-GL model:Infinix_X6815D device:Infinix-X6815D"
    tcp5555 = "192.168.1.52:5555 device product:X6815D-GL model:Infinix_X6815D device:Infinix-X6815D"
    usb = "0953925324001286 device product:X6815D-GL model:Infinix_X6815D device:Infinix-X6815D"
    assert bench.select_serial("\n".join([sam, tls, ephem, tcp5555, usb])) == "0953925324001286"
    assert bench.select_serial("\n".join([sam, tls, ephem, tcp5555])) == "192.168.1.52:5555"
    assert bench.select_serial("\n".join([sam, tls, ephem])) == "adb-0953925324001286-5g4Eab._adb-tls-connect._tcp"


def test_run_live_pins_adb_phone_to_infinix_model_and_cache(tmp_path, monkeypatch):
    captured = {}
    cache_file = tmp_path / "transports.json"
    cache_file.write_text(
        json.dumps({"transports": ["adb-0953925324001286-5g4Eab._adb-tls-connect._tcp"], "device_model": "Infinix_X6815D"}),
        encoding="utf-8",
    )

    def capture_phone(adb, serial, guard, **kwargs):
        captured.update({"adb": adb, "serial": serial, **kwargs})
        def _shell(command: str, timeout: int = 60) -> str:
            if command == "am get-current-user":
                return "0"
            if "/proc/meminfo" in command:
                return "MemTotal: 7938048 kB\nMemFree: 612352 kB\nMemAvailable: 3891200 kB\nSwapTotal: 3145724 kB\nSwapFree: 2621440 kB\n"
            if "/proc/loadavg" in command:
                return "1.85 1.42 1.18 2/1120 14820\n"
            return "30000"

        return SimpleNamespace(
            guard=guard,
            shell=_shell,
            switch_user=lambda _u: None,
            stop_user=lambda _u: None,
            battery=lambda: SimpleNamespace(temperature_c=36.0, level=90),
        )

    monkeypatch.setattr(bench, "SHARED_DATA", tmp_path)
    monkeypatch.setattr(bench, "WORKTREE_DATA", tmp_path / "wt_data")
    (tmp_path / "status.json").write_text(json.dumps({"state": "idle"}), encoding="utf-8")
    monkeypatch.setattr(bench, "PhoneLock", lambda **_kw: SimpleNamespace(acquire=lambda **_kw: None, release=lambda: True))
    monkeypatch.setattr(bench, "can_live_search", lambda *_args, **_kw: (True, ""))
    monkeypatch.setattr(bench, "discover_serial", lambda _adb: "192.168.1.52:36065")
    monkeypatch.setattr(bench, "AdbPhone", capture_phone)
    monkeypatch.setattr(bench, "wake_screen_stealth", lambda *_args, **_kw: None)
    monkeypatch.setattr(bench, "restore_screen_timeout", lambda *_args, **_kw: None)
    monkeypatch.setattr(bench, "ensure_standby_active", lambda *_args, **_kw: None)
    monkeypatch.setattr(bench, "ensure_vpn", lambda *_args, **_kw: False)
    monkeypatch.setattr(bench, "vpn_state", lambda *_args, **_kw: {"up": False, "sfa_alive": False})
    monkeypatch.setattr(bench.timezone, "set_zone", lambda *_args, **_kw: None)

    bench.run_live("instagram", minutes=3, sample_feed=0, label="pin", out_dir=tmp_path,
                   allow_writes=False, now=lambda: datetime(2026, 12, 15, 3, 5, tzinfo=bench.WIB))
    assert captured["serial"] == "192.168.1.52:36065"
    assert captured["usb_serial"] == "0953925324001286"
    assert captured["expected_model"] == bench.MODEL
    assert captured["transport_cache"] == cache_file


def test_run_live_aggregates_feed_swipe_checkpoints(tmp_path, monkeypatch):
    def make_phone(_adb, _serial, guard, **_kw):
        def _shell(command: str, timeout: int = 60) -> str:
            if command == "am get-current-user":
                return "11"
            if "/proc/meminfo" in command:
                return "MemTotal: 7938048 kB\nMemFree: 612352 kB\nMemAvailable: 3891200 kB\nSwapTotal: 3145724 kB\nSwapFree: 2621440 kB\n"
            if "/proc/loadavg" in command:
                return "1.85 1.42 1.18 2/1120 14820\n"
            return "30000"

        return SimpleNamespace(
            guard=guard,
            shell=_shell,
            switch_user=lambda _u: None,
            stop_user=lambda _u: None,
            battery=lambda: SimpleNamespace(temperature_c=36.0, level=90),
        )

    raw_screen = SimpleNamespace(
        elements=lambda *, force_ocr=False: [Element(text="YouTube")],
        detach=lambda: None,
        size=lambda: (1080, 2460),
    )

    class SwipeWorker:
        package = "com.google.android.youtube"

        def __init__(self, driver):
            self.driver = driver
            self.spec = driver.spec
            self.poster = SimpleNamespace(_open=lambda: None, _back_to_feed=lambda: None)

        def _read_you_channel_and_handle(self):
            return ("vtubers", "vtubersclips90")

        def _run_seed_phase(self):
            self.driver.emit({"t": "feed_swipe", "app": "youtube", "moved": False, "retry": False})
            self.driver.emit({"t": "feed_swipe", "app": "youtube", "moved": True, "retry": True})
            self.driver.emit({"t": "feed_swipe", "app": "youtube", "moved": True, "retry": False})

    monkeypatch.setattr(bench, "SHARED_DATA", tmp_path)
    monkeypatch.setattr(bench, "WORKTREE_DATA", tmp_path / "wt_data")
    (tmp_path / "status.json").write_text(json.dumps({"state": "idle"}), encoding="utf-8")
    monkeypatch.setattr(bench, "PhoneLock", lambda **_kw: SimpleNamespace(acquire=lambda **_kw: None, release=lambda: True))
    monkeypatch.setattr(bench, "can_live_search", lambda *_args, **_kw: (True, ""))
    monkeypatch.setattr(bench, "discover_serial", lambda _adb: "0953925324001286")
    monkeypatch.setattr(bench, "AdbPhone", make_phone)
    monkeypatch.setattr(bench, "wake_screen_stealth", lambda *_args, **_kw: None)
    monkeypatch.setattr(bench, "restore_screen_timeout", lambda *_args, **_kw: None)
    monkeypatch.setattr(bench, "ensure_standby_active", lambda *_args, **_kw: None)
    monkeypatch.setattr(bench, "ensure_vpn", lambda *_args, **_kw: True)
    monkeypatch.setattr(bench, "vpn_state", lambda *_args, **_kw: {"up": True, "sfa_alive": True})
    monkeypatch.setattr(bench, "vpn_ready", lambda _st: True)
    monkeypatch.setattr(bench.timezone, "set_zone", lambda *_args, **_kw: None)
    monkeypatch.setattr(bench.U2Screen, "connect", lambda *_args, **_kw: raw_screen)
    monkeypatch.setitem(bench.RUNNERS, "youtube", SwipeWorker)
    monkeypatch.setattr(bench, "default_ledger_path", lambda _p: tmp_path / "ledger.json")

    report = bench.run_live("youtube", minutes=3, sample_feed=0, label="swipes", out_dir=tmp_path,
                            allow_writes=False, now=lambda: datetime(2026, 12, 15, 3, 12, tzinfo=bench.WIB))
    cp = report["cases"][0]["checkpoints"]
    assert cp["swipes_total"] == 2
    assert cp["swipes_not_moved"] == 1
    assert cp["swipes_retry_recovered"] == 1


def test_sample_probe_feed_stops_before_deadline_and_reuses_guarded_screen(monkeypatch):
    frames = [
        [Element(text="clip0")],
        [Element(text="clip1")],
        [Element(text="clip2")],
        [Element(text="clip3")],
    ]
    raw_reads = [0]
    now_t = [datetime(2026, 12, 15, 3, 25, 0, tzinfo=bench.WIB)]
    deadline = datetime(2026, 12, 15, 3, 25, 14, tzinfo=bench.WIB)

    class RawScreen:
        def size(self):
            return (1080, 2400)

        def elements(self, *, force_ocr=False):
            idx = min(raw_reads[0], len(frames) - 1)
            raw_reads[0] += 1
            return list(frames[idx])

    screen = bench.GuardedScreen(RawScreen(), lambda: None, lambda *_a, **_kw: None, False)

    def swipe():
        # Production swipe_next_feed_item reads elements() to check feed movement, advancing GuardedScreen.current.
        screen.elements()
        now_t[0] += timedelta(seconds=7)

    driver = SimpleNamespace(check_environment=lambda: None, swipe_next_feed_item=swipe)
    gate = SimpleNamespace(
        driver=driver,
        platform="instagram",
        screen=screen,
        read=lambda: bench.filter_app_elements(screen.elements()),
        tap=lambda *_args, **_kw: True,
    )
    worker = SimpleNamespace(poster=SimpleNamespace(_back_to_feed=lambda: None))
    monkeypatch.setattr(bench, "PhoneGateReader", lambda _worker: gate)
    monkeypatch.setattr(bench, "reel_metadata", lambda els: ("hololive", els[0].text))

    result = bench.CaseResult("deadline", "instagram", "seed")
    bench.sample_probe_feed(worker, result, 10, deadline=deadline, now=lambda: now_t[0])
    # 0s read(0), swipe (+7s -> read 1), swipe (+14s -> read 2), next iteration has 6s < 8s -> stops!
    assert result.checkpoints["feed_positions_read"] == 2
    assert raw_reads[0] == 2
    assert (result.feed_hits, result.feed_total) == (2, 2)

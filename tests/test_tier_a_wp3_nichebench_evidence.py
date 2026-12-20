"""Tier A Hardening WP3 regression tests (C2, C3, C5, C7, C8, C9, C10/H-C12-2, H-C12-1)."""

from __future__ import annotations

import json
import logging
import random
from contextlib import nullcontext
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image, ImageDraw

from robotapp.adb import AdbLinkLostError, AdbPhone
from robotapp.errors import NeedsHuman, NonRecoverableStop
from robotapp.fake import FakePhone, FakeScreen, fake_guard
from robotapp.ui import Element
from robotapp.warmup import creators, feed_enrich, learned_creators, nichebench as bench
from robotapp.warmup.base import SessionCutoff, WarmupSessionDriver
from robotapp.warmup.learned_creators import DEFAULT_LEARNED_CREATORS_PATH, load_learned_handles, observe_matched_clip
from robotapp.warmup.playback_proof import PlaybackProofObserver, analyze_crop_image
from robotapp.warmup.replay_screen import SimClock, build_vtubers_spec
from robotapp.window import LockHeld, OutsideWindow, WIB
from tools import nsf2_evidence as ev
from tools.nsf2_metrics import score as score_metrics

TT_PKG = "com.zhiliaoapp.musically"
IG_PKG = "com.instagram.android"


def _tt_el(rid: str, **kwargs) -> Element:
    return Element(resource_id=f"{TT_PKG}:id/{rid}", **kwargs)


def _tt_player(author: str = "plaincreator", caption: str = "Wait for the ending…more") -> list[Element]:
    return [
        _tt_el("player_view", desc="Video", bounds=(0, 0, 1080, 2150)),
        Element(desc="Like video. 120 likes", bounds=(940, 1300, 1060, 1400), clickable=True),
        _tt_el("title", text=author, bounds=(48, 1720, 460, 1775)),
        _tt_el("desc", text=caption, bounds=(48, 1790, 780, 1850), clickable=True),
    ]


def _make_moving_frame(phase: int, *, width: int = 360, height: int = 820) -> Image.Image:
    img = Image.new("RGB", (width, height), (20, 24, 34))
    draw = ImageDraw.Draw(img)
    shift_x = (phase * 41) % width
    shift_y = (phase * 53) % height
    for row in range(10):
        for col in range(7):
            x = (col * 52 + shift_x) % width
            y = (row * 74 + shift_y) % height
            r = (40 + (row * 31 + phase * 59) % 190)
            g = (50 + (col * 43 + phase * 67) % 180)
            b = (60 + ((row + col) * 29 + phase * 37) % 170)
            draw.rectangle((x, y, min(width, x + 36), min(height, y + 48)), fill=(r, g, b))
    return img


def _make_crop_files(run_dir: Path, idx: int) -> list[dict]:
    crops_dir = run_dir / "playback_crops"
    crops_dir.mkdir(parents=True, exist_ok=True)
    frames: list[dict] = []
    for k, (stage, ts) in enumerate((("start", 0.0), ("middle", 6.0), ("end", 12.0))):
        rnd = random.Random(idx * 100 + k + 7)
        raw = bytes(rnd.randrange(256) for _ in range(48 * 48 * 3))
        img = Image.frombytes("RGB", (48, 48), raw)
        rel = f"playback_crops/watch-{idx:03d}-{stage}.png"
        img.save(run_dir / rel)
        frames.append(
            {
                "stage": stage,
                "ts": ts,
                "crop_path": rel,
                "sha256": analyze_crop_image(img, stage=stage, ts=ts).sha256,
            }
        )
    return frames


class _FakeScreencapPhone:
    def __init__(self, frames: list[Image.Image]) -> None:
        self._frames = list(frames)
        self.serial = "fake:5555"

    def battery(self):
        return SimpleNamespace(temperature_c=36.0, level=85)

    def screencap(self, local: Path) -> None:
        img = self._frames.pop(0) if self._frames else _make_moving_frame(99)
        local.parent.mkdir(parents=True, exist_ok=True)
        img.save(local, format="PNG")


class _InteractiveScreen:
    """Minimal interactive screen mock (not in _REPLAY_SCREEN_CLASSES)."""

    def __init__(
        self,
        frames: list[list[Element]],
        *,
        current: list[Element] | None = None,
        phone: object | None = None,
        focused_window_fn=None,
    ) -> None:
        self._frames = [list(f) for f in frames]
        self._idx = 0
        self.tap_xys: list[tuple[int, int]] = []
        self.taps: list[Element] = []
        self.back_calls = 0
        if current is not None:
            self.current = list(current)
        if phone is not None:
            self.phone = phone
        if focused_window_fn is not None:
            self.focused_window = focused_window_fn

    def size(self) -> tuple[int, int]:
        return (1080, 2460)

    def elements(self, *, force_ocr: bool = False) -> list[Element]:
        frame = self._frames[min(self._idx, len(self._frames) - 1)]
        if self._idx + 1 < len(self._frames):
            self._idx += 1
        return list(frame)

    def tap_xy(self, x: int, y: int) -> None:
        self.tap_xys.append((x, y))

    def tap(self, el: Element) -> None:
        self.taps.append(el)

    def press_back(self) -> None:
        self.back_calls += 1


# ---------------------------------------------------------------------------
# C2: WatchEvidence.detach() restores driver hooks before post-seed feed phase
# ---------------------------------------------------------------------------


def test_c2_watch_evidence_detach_restores_driver_hooks_idempotently(tmp_path: Path) -> None:
    clock = SimClock()
    spec = build_vtubers_spec("tiktok", watch_time_s=60)
    phone = FakePhone(guard=fake_guard())
    screen = FakeScreen(elements=_tt_player("@hololive_official", "hololive clip"))
    emitted: list[dict] = []
    driver = WarmupSessionDriver(
        spec,
        phone,
        screen,
        emitted.append,
        clock=clock.now,
        sleep=clock.sleep,
        wall_clock=lambda: datetime(2026, 12, 16, 1, 0, tzinfo=WIB),
    )
    worker = SimpleNamespace(driver=driver, spec=spec, phone=phone, screen=screen)

    orig_watch = driver.watch_slice_loop
    orig_emit = driver.emit
    orig_begin = driver.begin_item
    assert not hasattr(driver, "nsf2_verified_count")

    watch = bench.WatchEvidence(worker, require_playback_proof=True, evidence_dir=tmp_path)
    assert driver.watch_slice_loop != orig_watch
    assert driver.emit != orig_emit
    assert driver.begin_item != orig_begin
    assert callable(driver.nsf2_verified_count)

    watch.detach()
    watch.detach()  # idempotent

    assert driver.watch_slice_loop == orig_watch
    assert driver.emit is orig_emit
    assert driver.begin_item == orig_begin
    assert not hasattr(driver, "nsf2_verified_count")

    # Subsequent feed-phase calls do not touch WatchEvidence state.
    driver.begin_item("niche", mode="feed")
    driver.watch_slice_loop(4.0)
    driver.emit({"t": "feed_niche_watch", "app": "tiktok"})
    driver.end_item()
    assert watch.metric_events == []
    assert watch.playback_evidence == []
    assert watch.events == []
    assert any(e.get("t") == "feed_niche_watch" for e in emitted)


def test_c2_run_live_detaches_watch_before_post_seed_sample_probe_feed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clock = SimClock()
    now_dt = datetime(2026, 12, 16, 14, 0, tzinfo=WIB)
    ledger_path = tmp_path / "ledger.json"
    ledger_path.write_text(json.dumps({"entries": []}), encoding="utf-8")

    feed_niche_els = [
        _tt_el("player_view", desc="Video", bounds=(0, 0, 1080, 2150)),
        Element(desc="Like video. 50 likes", bounds=(940, 1300, 1060, 1400), clickable=True),
        Element(desc="Read or add comments. 5 comments", bounds=(940, 1500, 1060, 1600), clickable=True),
        Element(text="For You", bounds=(500, 100, 700, 170), selected=True),
        _tt_el("title", text="Kobo Kanaeru", bounds=(48, 1720, 460, 1775)),
        _tt_el("desc", text="Morning karaoke clip #hololive", bounds=(48, 1790, 780, 1850)),
    ]
    feed_off_els = [
        _tt_el("player_view", desc="Video", bounds=(0, 0, 1080, 2150)),
        Element(desc="Like video. 10 likes", bounds=(940, 1300, 1060, 1400), clickable=True),
        Element(desc="Read or add comments. 1 comments", bounds=(940, 1500, 1060, 1600), clickable=True),
        Element(text="For You", bounds=(500, 100, 700, 170), selected=True),
        _tt_el("title", text="RandomChef", bounds=(48, 1720, 460, 1775)),
        _tt_el("desc", text="How to boil pasta fast", bounds=(48, 1790, 780, 1850)),
    ]
    screen_state = {"els": feed_niche_els, "swipes": 0}

    from robotapp.human import Humanizer

    class _StubScreen:
        def __init__(self):
            self.human = Humanizer()

        def size(self):
            return (1080, 2460)

        def elements(self, *, force_ocr=False):
            return list(screen_state["els"])

        def swipe_curve(self, _plan):
            screen_state["swipes"] += 1
            screen_state["els"] = feed_off_els

        def swipe_up(self):
            self.swipe_curve(None)

        def detach(self):
            return None

    class _SeedThenFeedWorker:
        package = TT_PKG

        def __init__(self, driver) -> None:
            self.driver = driver
            self.spec = driver.spec
            self.phone = driver.phone
            self.screen = driver.screen
            self.poster = SimpleNamespace(_open=lambda: None, _back_to_feed=lambda: None)

        def _on_foryou(self, _els) -> bool:
            return True

        def _extract_meta(self, els) -> tuple[str, str]:
            a = next((e.text for e in els if e.resource_id.endswith(":id/title")), "")
            c = next((e.text for e in els if e.resource_id.endswith(":id/desc")), "")
            return a, c

        def _run_seed_phase(self) -> bool:
            # No seed watches needed; we are verifying post-seed feed does not mutate playback_evidence.
            return True

    def _fake_shell(cmd: str, **_k) -> str:
        if "get-current-user" in cmd:
            return "11"
        if "/proc/meminfo" in cmd or "meminfo" in cmd:
            return "MemTotal: 8192000 kB\nMemAvailable: 3200000 kB\nSwapTotal: 2048000 kB\nSwapFree: 2048000 kB\n"
        if "/proc/loadavg" in cmd or "loadavg" in cmd:
            return "1.20 1.10 1.00 1/200 1234\n"
        if "dumpsys window" in cmd or "dumpsys activity" in cmd:
            return f"mCurrentFocus=Window{{123 u11 {TT_PKG}/com.ss.android.ugc.aweme.main.MainActivity}}"
        return "60000"

    fake_phone = SimpleNamespace(
        serial="0953925324001286",
        transport_kind="usb",
        expected_model=bench.MODEL,
        guard=SimpleNamespace(check=lambda *_a: None, cleanup=nullcontext),
        battery=lambda: SimpleNamespace(temperature_c=37.0, level=88),
        shell=_fake_shell,
        focused_window=lambda: f"mCurrentFocus=Window{{123 u11 {TT_PKG}/com.ss.android.ugc.aweme.main.MainActivity}}",
        switch_user=lambda _u: None,
        stop_user=lambda _u: None,
        force_stop=lambda *_a, **_k: None,
        screencap=lambda p: _make_moving_frame(1).save(p, format="PNG"),
    )

    captured_drivers: list[bench.ProbeDriver] = []

    import robotapp.vpn as vpn_mod

    monkeypatch.setattr(bench, "frozen_checksum", lambda: "chk")
    monkeypatch.setattr(bench, "PhoneLock", lambda **_kw: SimpleNamespace(acquire=lambda **_k: True, release=lambda: True))
    monkeypatch.setattr(bench, "check_main_status_idle", lambda: None)
    monkeypatch.setattr(bench, "default_ledger_path", lambda _root: ledger_path)
    monkeypatch.setattr(bench, "can_live_search", lambda *_a, **_k: (True, "ok"))
    monkeypatch.setattr(bench, "open_pinned_usb_phone", lambda *_a, **_k: fake_phone)
    monkeypatch.setattr(bench, "wake_screen_stealth", lambda *_a, **_k: None)
    monkeypatch.setattr(bench, "ensure_standby_active", lambda *_a, **_k: None)
    monkeypatch.setattr(bench, "ensure_vpn", lambda *_a, **_k: True)
    monkeypatch.setattr(vpn_mod, "vpn_state", lambda *_a, **_k: {"up": True, "sfa_alive": True})
    monkeypatch.setattr(vpn_mod, "vpn_ready", lambda _s: True)
    monkeypatch.setattr(vpn_mod, "recovery_foreground", lambda *_a, **_k: (TT_PKG, 11))
    monkeypatch.setattr(bench, "vpn_state", lambda *_a, **_k: {"up": True, "sfa_alive": True})
    monkeypatch.setattr(bench, "vpn_ready", lambda _s: True)
    monkeypatch.setattr(bench.U2Screen, "connect", staticmethod(lambda *_a, **_k: _StubScreen()))
    monkeypatch.setattr(bench, "verify_u2_binding", lambda *_a, **_k: None)
    monkeypatch.setattr(bench, "verify_probe_account", lambda *_a, **_k: bench.HANDLES["tiktok"])
    monkeypatch.setattr(bench, "cleanup_probe", lambda *_a, **_k: None)
    monkeypatch.setattr(bench.timezone, "set_zone", lambda *_a, **_k: None)
    monkeypatch.setattr(bench, "refresh_feed_tab", lambda _w: True)
    monkeypatch.setitem(bench.RUNNERS, "tiktok", _SeedThenFeedWorker)
    orig_probe_driver = bench.ProbeDriver

    def _make_driver(*a, **k):
        drv = orig_probe_driver(*a, clock=clock.now, **k)
        captured_drivers.append(drv)
        return drv

    monkeypatch.setattr(bench, "ProbeDriver", _make_driver)

    rep = bench.run_live(
        "tiktok",
        minutes=5.0,
        sample_feed=2,
        label="c2_detach",
        out_dir=tmp_path / "out",
        allow_writes=False,
        vtubers_build_probe=True,
        now=lambda: now_dt,
        sleep=clock.sleep,
    )
    out = Path(rep["output_dir"])
    assert captured_drivers and captured_drivers[0]._learned_creators_path == out / "learned_creators.json"
    assert captured_drivers[0]._learned_creators_path != DEFAULT_LEARNED_CREATORS_PATH
    ev_payload = json.loads((out / "playback_evidence.json").read_text(encoding="utf-8"))
    events_log = json.loads((out / "events.json").read_text(encoding="utf-8"))

    # Feed phase DID watch the niche feed item (logged in events.json)...
    assert any(e.get("t") == "feed_niche_watch" for e in events_log)
    # ...but NEVER mutated WatchEvidence's playback_evidence or metric_events after watch.score()!
    assert ev_payload["metric_events"] == []
    assert ev_payload["evidence"] == []
    assert score_metrics(ev_payload["metric_events"]) == ev_payload["nsf2_metrics"]


# ---------------------------------------------------------------------------
# C3: tools/nsf2_evidence.py _backed_proof passes creator_handle & signals
# ---------------------------------------------------------------------------


def test_c3_backed_proof_accepts_seed_handle_and_structured_signals_and_rejects_off_niche(tmp_path: Path) -> None:
    canon = ev._canon()
    assert canon is not None

    def _row(idx: int, author: str, caption: str, **extra) -> dict:
        ident = [author, caption]
        return {
            "t": "playback_proof",
            "video_id": f"yt-c3-{idx}",
            "app": "youtube",
            "spent_s": 12.0,
            "niche_hit": True,
            "verified": True,
            "reason": "verified_motion_and_identity",
            "start_identity": ident,
            "middle_identity": ident,
            "end_identity": ident,
            "identity_stable": True,
            "pairs": [{"passed": True}, {"passed": True}],
            "frames": _make_crop_files(tmp_path, idx),
            **extra,
        }

    # 1. Seed handle @IRyS with generic non-keyword caption -> backed via creator_handle!
    irys_proof = ev._backed_proof(_row(1, "@IRyS", "Good morning karaoke"), tmp_path, canon, "youtube")
    assert irys_proof is not None
    assert irys_proof["text_backed"] is True
    assert irys_proof["creator"] == "irys"

    # 2. Structured audio signal in niche_signals -> backed!
    audio_proof = ev._backed_proof(
        _row(2, "plainclipper", "Late night jam", niche_signals={"audio": "SSS - Hololive Idol Project"}),
        tmp_path,
        canon,
        "youtube",
    )
    assert audio_proof is not None
    assert audio_proof["text_backed"] is True

    # 3. Structured search_topic signal -> backed!
    topic_proof = ev._backed_proof(
        _row(3, "plainclipper", "Funny highlight", search_topic="hololive english"),
        tmp_path,
        canon,
        "youtube",
    )
    assert topic_proof is not None
    assert topic_proof["text_backed"] is True

    # 4. Off-niche creator + non-niche audio -> strictly rejected!
    off_proof = ev._backed_proof(
        _row(4, "randomchef", "Pasta recipe", niche_signals={"audio": "Original audio"}),
        tmp_path,
        canon,
        "youtube",
    )
    assert off_proof is None

    # 5. Empty caption or niche_hit=False -> strictly rejected!
    assert ev._backed_proof(_row(5, "@IRyS", ""), tmp_path, canon, "youtube") is None
    assert ev._backed_proof(_row(6, "@IRyS", "Good morning", niche_hit=False), tmp_path, canon, "youtube") is None


def test_c3_watch_evidence_records_structured_niche_signals_for_backed_proof(tmp_path: Path) -> None:
    clock = SimClock()
    spec = build_vtubers_spec("tiktok", watch_time_s=60)
    phone = _FakeScreencapPhone([_make_moving_frame(1), _make_moving_frame(2), _make_moving_frame(3)])
    els = [
        _tt_el("player_view", desc="Video", bounds=(0, 0, 1080, 2150)),
        Element(desc="Like video. 50 likes", bounds=(940, 1300, 1060, 1400), clickable=True),
        Element(desc="Read or add comments. 5 comments", bounds=(940, 1500, 1060, 1600), clickable=True),
        _tt_el("title", text="plainclipper", bounds=(48, 1720, 460, 1775)),
        _tt_el("desc", text="Late night studio jam", bounds=(48, 1790, 780, 1850)),
        _tt_el("ptm", text="SSS - Hololive Idol Project", bounds=(48, 1975, 760, 2020)),
        _tt_el("vp6", text="Search: hololive idol project", bounds=(48, 2030, 760, 2080)),
    ]
    screen = FakeScreen(elements=els)
    driver = WarmupSessionDriver(
        spec,
        phone,
        screen,
        lambda _e: None,
        clock=clock.now,
        sleep=clock.sleep,
        wall_clock=lambda: datetime(2026, 12, 16, 1, 0, tzinfo=bench.WIB),
    )
    worker = SimpleNamespace(
        driver=driver,
        spec=spec,
        phone=phone,
        screen=screen,
        _extract_meta=lambda cur: (
            next((e.text for e in cur if e.resource_id.endswith(":id/title")), ""),
            next((e.text for e in cur if e.resource_id.endswith(":id/desc")), ""),
        ),
    )
    watch = bench.WatchEvidence(worker, require_playback_proof=True, evidence_dir=tmp_path)
    driver.begin_item("niche", mode="search_stream")
    driver.watch_slice_loop(10.0)
    driver.end_item()
    watch.detach()

    proof_rows = [r for r in watch.playback_evidence if r.get("t") == "playback_proof"]
    assert len(proof_rows) == 1
    row = proof_rows[0]
    assert row["niche_hit"] is True
    assert "Hololive Idol Project" in row["niche_signals"]["audio"]
    canon = ev._canon()
    assert canon is not None
    backed = ev._backed_proof(row, tmp_path, canon, "tiktok")
    assert backed is not None
    assert backed["text_backed"] is True


# ---------------------------------------------------------------------------
# C5: playback_proof.py never leaks observed_sleep onto driver.sleep
# ---------------------------------------------------------------------------


def test_c5_playback_proof_restores_driver_sleep_when_watch_skips_mid_sleep(tmp_path: Path) -> None:
    clock = SimClock()
    phone = _FakeScreencapPhone([_make_moving_frame(1), _make_moving_frame(2), _make_moving_frame(3)])

    def orig_sleep(sec: float) -> None:
        clock.sleep(sec)

    driver = SimpleNamespace(sleep=orig_sleep, _playback_proof_active=False)
    observer = PlaybackProofObserver(phone, "tiktok", clock=clock.now, crop_dir=tmp_path / "crops", rel_root=tmp_path)
    state = {
        "identity": ("hololive_official", "hololive clip"),
        "ad_detected": False,
        "real_player": True,
        "paused_or_loading": False,
        "player_time_s": None,
    }

    # watch_fn returns without calling driver.sleep, forcing post-watch capture_middle().
    spent, verdict, _ = observer.observe_watch(
        driver,
        lambda s: s,
        8.0,
        long_form=False,
        start_state=state,
        read_end_state=lambda: state,
    )
    assert spent == 8.0
    assert driver.sleep is orig_sleep
    assert driver._playback_proof_active is False


def test_c5_playback_proof_restores_driver_sleep_on_capture_middle_fatal_stop(tmp_path: Path) -> None:
    clock = SimClock()
    phone = _FakeScreencapPhone([_make_moving_frame(1), _make_moving_frame(2)])

    def orig_sleep(sec: float) -> None:
        clock.sleep(sec)

    driver = SimpleNamespace(sleep=orig_sleep, _playback_proof_active=False)
    observer = PlaybackProofObserver(phone, "tiktok", clock=clock.now, crop_dir=tmp_path / "crops", rel_root=tmp_path)
    state = {
        "identity": ("hololive_official", "hololive clip"),
        "ad_detected": False,
        "real_player": True,
        "paused_or_loading": False,
        "player_time_s": None,
    }

    def _boom():
        raise SessionCutoff("window_cutoff", "stop")

    with pytest.raises(SessionCutoff):
        observer.observe_watch(
            driver,
            lambda s: s,
            8.0,
            long_form=False,
            start_state=state,
            read_end_state=_boom,
        )
    assert driver.sleep is orig_sleep
    assert driver._playback_proof_active is False


# ---------------------------------------------------------------------------
# C7: creators.py blocks off-limits GTA 6 Clips unconditionally
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "brand",
    [
        "a71775cde9e44208b00c71b2be00fdce",
        "A71775CDE9E44208B00C71B2BE00FDCE",
        "a71775cd",
        "gta6",
        "GTA 6",
        "gta6clips",
        "GTA 6 Clips",
        "gta_6_clips",
        "Grand Theft Auto 6",
    ],
)
def test_c7_off_limits_gta6_brand_blocked_even_with_extra_learned_creator_and_ocr(brand: str) -> None:
    assert creators.niche_terms(brand, extra_keywords={"gta6", "rockstar", "hololive"}) == set()
    assert (
        creators.niche_reason(
            "gta 6 trailer rockstar hololive",
            brand,
            extra_keywords={"gta6", "rockstar", "hololive"},
            creator_handle="@rockstar_fan",
            learned_handles={"rockstar_fan"},
            ocr_text="gta6 hololive",
        )
        == ""
    )
    assert (
        creators.is_niche(
            "gta 6 trailer rockstar",
            brand,
            extra_keywords={"gta6", "rockstar"},
            creator_handle="@rockstar_fan",
            learned_handles={"rockstar_fan"},
            ocr_text="gta6",
        )
        is False
    )
    assert creators.known_brand(brand) is False
    assert creators.seed_creators(brand) == []
    assert creators.platform_seed_allowlist(brand, "tiktok") == {}


# ---------------------------------------------------------------------------
# C8: feed_enrich.py SystemUI raw_elements / U2Screen focus + Step 2 ad/LIVE guard
# ---------------------------------------------------------------------------


def test_c8_enrich_blocks_tap_via_raw_elements_systemui_and_allows_benign_status_bar() -> None:
    app_els = _tt_player("plaincreator", "Wait for the ending…more")
    blocking_raw = app_els + [
        Element(
            resource_id="com.android.systemui:id/notification_panel",
            text="Notification shade",
            bounds=(0, 0, 1080, 1200),
        )
    ]
    screen = _InteractiveScreen([app_els])
    res = feed_enrich.enrich_feed_niche(
        "tiktok",
        screen,
        app_els,
        raw_elements=blocking_raw,
        brand="vtubers",
        creator="plaincreator",
        caption="Wait for the ending…more",
        allow_ocr=False,
        allow_image_check=False,
        sleep=lambda _s: None,
    )
    assert screen.tap_xys == []
    assert screen.taps == []
    assert res.caption_expanded is False

    # Benign top status-bar chrome should NOT falsely block normal caption expand.
    benign_raw = app_els + [
        Element(resource_id="com.android.systemui:id/clock", text="14:00", bounds=(30, 10, 150, 70)),
    ]
    expanded_els = _tt_player("plaincreator", "Wait for the ending Kobo Kanaeru #hololive")
    screen2 = _InteractiveScreen([expanded_els])
    res2 = feed_enrich.enrich_feed_niche(
        "tiktok",
        screen2,
        app_els,
        raw_elements=benign_raw,
        brand="vtubers",
        creator="plaincreator",
        caption="Wait for the ending…more",
        allow_ocr=False,
        allow_image_check=False,
        sleep=lambda _s: None,
    )
    assert len(screen2.tap_xys) >= 1
    assert res2.source == "caption_expand"


@pytest.mark.parametrize(
    "focus_str",
    [
        "mCurrentFocus=Window{123 u0 com.android.systemui/com.android.systemui.statusbar.phone.StatusBar}",
        "mCurrentFocus=Window{123 u0 NotificationShade}",
        "mCurrentFocus=Window{123 u0 Keyguard}",
        "mCurrentFocus=Window{123 u0 com.google.android.permissioncontroller/GrantPermissionsActivity}",
        "mCurrentFocus=null",
    ],
)
def test_c8_enrich_u2screen_without_current_or_raw_elements_checks_focused_window(focus_str: str) -> None:
    app_els = _tt_player("plaincreator", "Wait for the ending…more")
    phone = SimpleNamespace(focused_window=lambda: focus_str)
    screen = _InteractiveScreen([app_els], phone=phone)  # no .current attribute, just like U2Screen
    assert not hasattr(screen, "current")

    res = feed_enrich.enrich_feed_niche(
        "tiktok",
        screen,
        app_els,
        brand="vtubers",
        creator="plaincreator",
        caption="Wait for the ending…more",
        allow_ocr=False,
        allow_image_check=False,
        sleep=lambda _s: None,
    )
    assert screen.tap_xys == []
    assert screen.taps == []
    assert res.caption_expanded is False


def test_c8_enrich_u2screen_focused_window_propagates_fatal_stop() -> None:
    app_els = _tt_player("plaincreator", "Wait for the ending…more")

    def _boom():
        raise OutsideWindow("blackout")

    screen = _InteractiveScreen([app_els], focused_window_fn=_boom)
    with pytest.raises(OutsideWindow):
        feed_enrich.enrich_feed_niche(
            "tiktok",
            screen,
            app_els,
            brand="vtubers",
            creator="plaincreator",
            caption="Wait for the ending…more",
            allow_ocr=False,
            allow_image_check=False,
            sleep=lambda _s: None,
        )
    assert screen.tap_xys == []


@pytest.mark.parametrize(
    "label",
    [
        "Sponsored",
        "Paid partnership",
        "Advertisement",
        "Promoted",
        "Shop now",
        "Install",
        "LIVE now",
        "Watch LIVE",
        "Tap to watch LIVE",
    ],
)
def test_c8_step2_never_taps_ad_or_live_card_even_when_called_directly(label: str) -> None:
    els = _tt_player("plaincreator", "Wait for the ending…more") + [
        Element(text=label, desc=label, bounds=(48, 1650, 340, 1710)),
    ]
    screen = _InteractiveScreen([els])
    res = feed_enrich.enrich_feed_niche(
        "tiktok",
        screen,
        els,
        brand="vtubers",
        creator="plaincreator",
        caption="Wait for the ending…more",
        allow_ocr=False,
        allow_image_check=False,
        sleep=lambda _s: None,
    )
    assert screen.tap_xys == []
    assert screen.taps == []
    assert res.caption_expanded is False


def test_c8_step2_never_taps_search_bar_or_non_player_screen() -> None:
    search_els = _tt_player("plaincreator", "Wait for the ending…more") + [
        _tt_el("search_query", text="hololive", bounds=(120, 80, 820, 160)),
    ]
    s1 = _InteractiveScreen([search_els])
    feed_enrich.enrich_feed_niche(
        "tiktok",
        s1,
        search_els,
        brand="vtubers",
        creator="plaincreator",
        caption="Wait for the ending…more",
        allow_ocr=False,
        allow_image_check=False,
        sleep=lambda _s: None,
    )
    assert s1.tap_xys == []

    # Non-player screen (no player_view / reel / shorts player controls)
    non_player = [
        _tt_el("title", text="plaincreator", bounds=(48, 1720, 460, 1775)),
        _tt_el("desc", text="Wait for the ending…more", bounds=(48, 1790, 780, 1850), clickable=True),
    ]
    s2 = _InteractiveScreen([non_player])
    feed_enrich.enrich_feed_niche(
        "tiktok",
        s2,
        non_player,
        brand="vtubers",
        creator="plaincreator",
        caption="Wait for the ending…more",
        allow_ocr=False,
        allow_image_check=False,
        sleep=lambda _s: None,
    )
    assert s2.tap_xys == []


# ---------------------------------------------------------------------------
# C9: ProbeDriver store isolation + learned_creators.py corrupt-store non-wipe
# ---------------------------------------------------------------------------


def test_c9_probe_driver_live_adb_phone_never_defaults_to_production_learned_creators(tmp_path: Path) -> None:
    spec = build_vtubers_spec("tiktok", watch_time_s=60)
    spec.test_mode = False
    live_phone = AdbPhone("adb", "0953925324001286", guard=fake_guard())
    screen = FakeScreen(elements=[])

    # Omitted learned_creators_path -> isolated probe path, NEVER DEFAULT_LEARNED_CREATORS_PATH.
    d1 = bench.ProbeDriver(spec, live_phone, screen, lambda _e: None, verify=lambda: None)
    assert d1._learned_creators_path == bench.PROBE_LEARNED_CREATORS_PATH
    assert d1._learned_creators_path != DEFAULT_LEARNED_CREATORS_PATH

    # Explicit None -> still isolated probe path on live AdbPhone.
    d2 = bench.ProbeDriver(
        spec, live_phone, screen, lambda _e: None, verify=lambda: None, learned_creators_path=None
    )
    assert d2._learned_creators_path == bench.PROBE_LEARNED_CREATORS_PATH
    assert d2._learned_creators_path != DEFAULT_LEARNED_CREATORS_PATH

    # Explicit run-scoped path is honored.
    run_store = tmp_path / "learned_creators.json"
    d3 = bench.ProbeDriver(
        spec, live_phone, screen, lambda _e: None, verify=lambda: None, learned_creators_path=run_store
    )
    assert d3._learned_creators_path == run_store


@pytest.mark.parametrize(
    "raw_bytes",
    [
        b"{truncated json",
        b"\xff\xfe\x00bad-utf8",
        b"[]",
        b'{"version": 1, "brands": []}',
        b'{"version": "oops", "brands": {}}',
    ],
)
def test_c9_learned_creators_corrupt_store_is_never_overwritten(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, raw_bytes: bytes
) -> None:
    store = tmp_path / "learned_creators.json"
    store.write_bytes(raw_bytes)
    with caplog.at_level(logging.WARNING, logger="robotapp"):
        promoted = observe_matched_clip(
            "vtubers", "tiktok", "@vt_clipper", "clip-1", min_clips=1, path=store
        )
    assert promoted is False
    assert store.read_bytes() == raw_bytes
    assert load_learned_handles("vtubers", platform="tiktok", path=store) == set()
    assert any("refusing to overwrite" in rec.message for rec in caplog.records)


def test_c9_learned_creators_missing_file_still_initializes_cleanly(tmp_path: Path) -> None:
    store = tmp_path / "fresh_learned_creators.json"
    assert not store.exists()
    assert observe_matched_clip("vtubers", "tiktok", "@vt_clipper", "clip-1", min_clips=1, path=store) is True
    assert store.is_file()
    assert "vt_clipper" in load_learned_handles("vtubers", platform="tiktok", path=store)


# ---------------------------------------------------------------------------
# C10 / H-C12-2: nichebench.py never swallows fatal stops
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "exc_factory",
    [
        lambda: OutsideWindow("blackout"),
        lambda: LockHeld("held"),
        lambda: NonRecoverableStop("captcha"),
        lambda: SessionCutoff("thermal_pause", "hot"),
        lambda: AdbLinkLostError("shell", 1, "lost"),
        lambda: NeedsHuman("login"),
    ],
)
def test_c10_sample_probe_feed_post_expand_reraises_fatal_stops(
    monkeypatch: pytest.MonkeyPatch, exc_factory
) -> None:
    spec = build_vtubers_spec("tiktok", watch_time_s=60)
    live_phone = AdbPhone("adb", "0953925324001286", guard=fake_guard())
    els = _tt_player("Kobo Kanaeru", "Wait for it…more")
    els_with_for_you = els + [Element(text="For You", bounds=(500, 100, 700, 170), selected=True)]
    calls = {"read": 0, "watch": 0}

    class _FailOnPostExpandScreen:
        def size(self):
            return (1080, 2460)

        def elements(self, *, force_ocr=False):
            calls["read"] += 1
            if calls["read"] == 1:
                return list(els_with_for_you)
            raise exc_factory()

    driver = SimpleNamespace(
        phone=live_phone,
        screen=_FailOnPostExpandScreen(),
        spec=spec,
        app_package=TT_PKG,
        sleep=lambda _s: None,
        check_environment=lambda *_a: None,
        end_item=lambda: None,
        watch_niche_item=lambda *_a, **_k: (calls.__setitem__("watch", calls["watch"] + 1) or (10.0, True)),
    )
    worker = SimpleNamespace(
        driver=driver,
        spec=spec,
        phone=live_phone,
        screen=driver.screen,
        poster=SimpleNamespace(_back_to_feed=lambda: None),
        _on_foryou=lambda _e: True,
        _extract_meta=lambda _e: ("Kobo Kanaeru", "Wait for it…more"),
    )
    monkeypatch.setattr(bench, "refresh_feed_tab", lambda _w: True)
    monkeypatch.setattr(
        bench,
        "enrich_feed_niche",
        lambda *_a, **_k: feed_enrich.EnrichedFeedResult(
            elements=els_with_for_you,
            creator="Kobo Kanaeru",
            caption="Wait for it #hololive",
            signals=feed_enrich.extract_niche_signals("tiktok", els_with_for_you, creator="Kobo Kanaeru", caption="#hololive"),
            reason="kw:hololive",
            source="caption_expand",
            caption_expanded=True,
        ),
    )

    result = bench.CaseResult("live_c10", "tiktok", "feed")
    with pytest.raises(type(exc_factory())):
        bench.sample_probe_feed(
            worker,
            result,
            1,
            deadline=datetime(2026, 12, 16, 15, 0, tzinfo=WIB),
            now=lambda: datetime(2026, 12, 16, 14, 0, tzinfo=WIB),
            refresh_feed=True,
            watch_niche=True,
        )
    assert calls["watch"] == 0


@pytest.mark.parametrize("fail_site", ["force_stop", "phone_close"])
@pytest.mark.parametrize(
    "exc_factory",
    [
        lambda: OutsideWindow("blackout"),
        lambda: LockHeld("held"),
        lambda: NonRecoverableStop("captcha"),
        lambda: SessionCutoff("user_guard", "wrong user"),
        lambda: AdbLinkLostError("shell", 1, "lost"),
        lambda: NeedsHuman("login"),
    ],
)
def test_c10_run_live_cleanup_reraises_fatal_stops_and_releases_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fail_site: str, exc_factory
) -> None:
    now_dt = datetime(2026, 12, 16, 14, 0, tzinfo=WIB)
    released = {"count": 0}
    exc_type = type(exc_factory())

    class _NoopWorker:
        package = TT_PKG

        def __init__(self, driver) -> None:
            self.driver = driver
            self.spec = driver.spec
            self.screen = driver.screen
            self.poster = SimpleNamespace(_open=lambda: None, _back_to_feed=lambda: None)

        def _run_seed_phase(self) -> bool:
            return True

    def _force_stop(*_a, **_k):
        if fail_site == "force_stop":
            raise exc_factory()

    def _close():
        if fail_site == "phone_close":
            raise exc_factory()

    def _c10_shell(cmd: str, **_k) -> str:
        if "get-current-user" in cmd:
            return "11"
        if "/proc/meminfo" in cmd or "meminfo" in cmd:
            return "MemTotal: 8192000 kB\nMemAvailable: 3200000 kB\nSwapTotal: 2048000 kB\nSwapFree: 2048000 kB\n"
        if "/proc/loadavg" in cmd or "loadavg" in cmd:
            return "1.20 1.10 1.00 1/200 1234\n"
        return "60000"

    fake_phone = SimpleNamespace(
        serial="0953925324001286",
        transport_kind="usb",
        expected_model=bench.MODEL,
        guard=SimpleNamespace(check=lambda *_a: None, cleanup=nullcontext),
        battery=lambda: SimpleNamespace(temperature_c=37.0, level=88),
        shell=_c10_shell,
        switch_user=lambda _u: None,
        stop_user=lambda _u: None,
        force_stop=_force_stop,
        close=_close,
    )
    fake_screen = SimpleNamespace(size=lambda: (1080, 2460), elements=lambda **_k: [], detach=lambda: None)

    monkeypatch.setattr(bench, "frozen_checksum", lambda: "chk")
    monkeypatch.setattr(
        bench,
        "PhoneLock",
        lambda **_kw: SimpleNamespace(
            acquire=lambda **_k: True,
            release=lambda: (released.__setitem__("count", released["count"] + 1) or True),
        ),
    )
    monkeypatch.setattr(bench, "check_main_status_idle", lambda: None)
    monkeypatch.setattr(bench, "default_ledger_path", lambda _root: tmp_path / "ledger.json")
    monkeypatch.setattr(bench, "can_live_search", lambda *_a, **_k: (True, "ok"))
    monkeypatch.setattr(bench, "open_pinned_usb_phone", lambda *_a, **_k: fake_phone)
    monkeypatch.setattr(bench, "wake_screen_stealth", lambda *_a, **_k: None)
    monkeypatch.setattr(bench, "ensure_standby_active", lambda *_a, **_k: None)
    monkeypatch.setattr(bench, "ensure_vpn", lambda *_a, **_k: True)
    monkeypatch.setattr(bench, "vpn_state", lambda *_a, **_k: {"up": True, "sfa_alive": True})
    monkeypatch.setattr(bench, "vpn_ready", lambda _s: True)
    monkeypatch.setattr(bench.U2Screen, "connect", staticmethod(lambda *_a, **_k: fake_screen))
    monkeypatch.setattr(bench, "verify_u2_binding", lambda *_a, **_k: None)
    monkeypatch.setattr(bench, "verify_probe_account", lambda *_a, **_k: bench.HANDLES["tiktok"])
    monkeypatch.setattr(bench, "cleanup_probe", lambda *_a, **_k: None)
    monkeypatch.setattr(bench.timezone, "set_zone", lambda *_a, **_k: None)
    monkeypatch.setitem(bench.RUNNERS, "tiktok", _NoopWorker)
    monkeypatch.setattr(
        bench,
        "WatchEvidence",
        lambda *_a, **_k: SimpleNamespace(
            score=lambda _res: None,
            detach=lambda: None,
            metric_events=[],
            playback_evidence=[],
            nsf2_metrics={"searches": 0, "niche_watches": 0},
            stream_verified=set(),
        ),
    )

    with pytest.raises(exc_type):
        bench.run_live(
            "tiktok",
            minutes=5.0,
            sample_feed=0,
            label="c10_clean",
            out_dir=tmp_path / "out",
            allow_writes=False,
            vtubers_build_probe=True,
            now=lambda: now_dt,
            sleep=lambda _s: None,
        )
    assert released["count"] == 1


# ---------------------------------------------------------------------------
# H-C12-1: _mkdir_with_retry avoids suffix compounding & raises on exhaustion
# ---------------------------------------------------------------------------


def test_h_c12_1_mkdir_with_retry_no_compounding_and_raises_on_exhaustion(tmp_path: Path) -> None:
    (tmp_path / "run").mkdir()
    (tmp_path / "run-1").mkdir()

    created = bench._mkdir_with_retry(tmp_path / "run", attempts=4, sleep=lambda _s: None)
    assert created == tmp_path / "run-2"
    assert created.is_dir()

    # Now exhaust all 4 attempts: run, run-1, run-2, run-3 all exist.
    (tmp_path / "run-3").mkdir()
    with pytest.raises(FileExistsError):
        bench._mkdir_with_retry(tmp_path / "run", attempts=4, sleep=lambda _s: None)
    assert not (tmp_path / "run-4").exists()
    assert not (tmp_path / "run-1-2-3-4").exists()

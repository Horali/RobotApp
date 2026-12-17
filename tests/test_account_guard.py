"""Offline tests for the fail-closed phone account guard across TikTok, Instagram, and YouTube."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from robotapp import cli
from robotapp.account_guard import preflight_warmup_account, resolve_expected_account, verify_warmup_account
from robotapp.bridge_events import BridgeClient, WarmupBridgeSink
from robotapp.errors import NonRecoverableStop, RobotError
from robotapp.fake import FakePhone, fake_warmup_guard
from robotapp.ui import Element
from robotapp.warmup import InstagramWarmup, TikTokWarmup, WarmupSessionDriver, WarmupSpec, YouTubeWarmup
from robotapp.warmup import brand_files
from robotapp.warmup.fake_screen import FakeWarmupScreen


def _vtubers_spec(platform: str, **overrides: Any) -> WarmupSpec:
    handle = {"tiktok": "vtubersclips70", "instagram": "horalixscripts8", "youtube": "vtubersclips90"}[platform]
    body: dict[str, Any] = {
        "proto": 1,
        "job_id": f"guard-{platform}",
        "brand": "vtubers Clips",
        "brand_id": "a3fbbea9b9fb493bb1473577aa94ad95",
        "user": 11,
        "proxy_id": "dbe4201d-8721-48e2-8488-e1c09ab59f3a",
        "profile_id": f"prof-{platform}",
        "platform": platform,
        "account_handle": handle,
        "day_index": 1,
        "targets": {"watch_time_s": 25, "likes": 1, "saves": 0, "follows": 0, "subscribes": 0, "comments": 0},
        "search_queries": ["vtuber clips"],
        "anchor_query": "vtubers",
        "niche_keywords": ["vtuber", "vtubers"],
        "test_mode": True,
    }
    body.update(overrides)
    return WarmupSpec.from_json(body)


def _write_brand_file(brands_dir: Path, doc: dict[str, Any]) -> Path:
    brands_dir.mkdir(parents=True, exist_ok=True)
    return brand_files.save_brand_file(doc, brands_dir)


def _sample_brand_doc(
    brand_id: str = "11111111222222223333333344444444",
    *,
    name: str = "Indo Brand",
    mode: str = "phone",
    user: int | None = 0,
    proxy_id: str | None = None,
    tt_handle: str = "indoclips",
    ig_handle: str = "indoclips_ig",
    yt_handle: str = "IndoClipsYT",
) -> dict[str, Any]:
    return {
        "schema_version": 1,
        "brand_id": brand_id,
        "brand_key": brand_id[:8],
        "name": name,
        "aliases": [name.lower()],
        "kind": "niche",
        "owner": "Queen Hora",
        "notes": "",
        "niche": {
            "topic": "gaming",
            "gaming": True,
            "keywords": ["gaming"],
            "search_queries": ["gaming clips"],
        },
        "platforms": {
            "tiktok": {"enabled": True, "handle": tt_handle, "package": "com.ss.android.ugc.trill" if user == 0 else "com.zhiliaoapp.musically", "email_type": "google_signin"},
            "instagram": {"enabled": True, "handle": ig_handle, "email_type": "gmail"},
            "youtube": {"enabled": True, "handle": yt_handle, "email_type": "gmail"},
        },
        "signin": {"route": "gmail", "gmail": "indobrand@gmail.com", "tiktok_email": None, "instagram_email": None},
        "device": {"mode": mode, "phone_model": "Infinix_X6815D", "phone_space_user": user, "chameleon_profile_ids": {}},
        "proxy_id": proxy_id,
        "locale": {"region": "ID" if user == 0 else "US", "timezone": "Asia/Jakarta" if user == 0 else "America/New_York", "language": "id-ID" if user == 0 else "en-US", "target_locale": "id-ID" if user == 0 else "en-US"},
        "caps": {"test_brand": False, "uncapped": False},
    }


def test_resolve_expected_account_rules_and_user0_no_proxy(tmp_path: Path) -> None:
    bdir = tmp_path / "brands"
    indo = _sample_brand_doc(user=0, proxy_id=None)
    _write_brand_file(bdir, indo)

    # User 0 brand with NO proxy is allowed!
    ok = resolve_expected_account(brand_id=indo["brand_id"], platform="tiktok", user=0, brands_dir=bdir)
    assert ok.ok is True and ok.expected_handle == "indoclips"

    # Wrong Android space fails closed
    wrong_space = resolve_expected_account(brand_id=indo["brand_id"], platform="tiktok", user=11, brands_dir=bdir)
    assert wrong_space.ok is False and wrong_space.reason == "wrong_space"

    # Spec handle disagreeing with brand file fails closed
    mismatch = resolve_expected_account(brand_id=indo["brand_id"], platform="tiktok", user=0, spec_handle="otherhandle", brands_dir=bdir)
    assert mismatch.ok is False and mismatch.reason == "spec_handle_mismatch"

    # Empty handle in brand file fails closed with needs_signup
    empty_ig = _sample_brand_doc(
        brand_id="aaaaaaaaaaaaaaaabbbbbbbbbbbbbbbb",
        name="Unsignup Brand",
        user=11,
        proxy_id="dbe4201d-8721-48e2-8488-e1c09ab59f3a",
        ig_handle="",
    )
    _write_brand_file(bdir, empty_ig)
    ns = resolve_expected_account(brand_id=empty_ig["brand_id"], platform="instagram", user=11, brands_dir=bdir)
    assert ns.ok is False and ns.reason == "needs_signup"

    # Laptop-only brand fails closed on phone
    laptop_doc = _sample_brand_doc(
        brand_id="ccccccccccccccccdddddddddddddddd",
        name="Laptop Only",
        mode="laptop",
        user=None,
        proxy_id=None,
    )
    _write_brand_file(bdir, laptop_doc)
    lap = resolve_expected_account(brand_id=laptop_doc["brand_id"], platform="tiktok", user=11, brands_dir=bdir)
    assert lap.ok is False and lap.reason == "wrong_device_mode"

    # Off-limits GTA 6 Clips always fails closed
    gta = resolve_expected_account(brand_id="a71775cde9e44208b00c71b2be00fdce", platform="tiktok", user=10, brands_dir=bdir)
    assert gta.ok is False and gta.reason == "off_limits_brand"


def test_warmup_spec_allows_user0_indo_brand_without_proxy_and_rejects_user0_with_proxy(tmp_path: Path, monkeypatch) -> None:
    bdir = tmp_path / "brands"
    indo = _sample_brand_doc(user=0, proxy_id=None)
    _write_brand_file(bdir, indo)
    monkeypatch.setenv("BRAND_FILES_DIR", str(bdir))

    spec = WarmupSpec.from_json({
        "proto": 1,
        "job_id": "indo-u0",
        "brand": "Indo Brand",
        "brand_id": indo["brand_id"],
        "user": 0,
        "proxy_id": "",
        "profile_id": "prof-indo",
        "platform": "tiktok",
        "day_index": 1,
        "targets": {"watch_time_s": 20},
    })
    assert spec.user == 0
    assert spec.account_handle == "indoclips"  # auto-filled from brand file

    with pytest.raises(RobotError, match="proxy"):
        WarmupSpec.from_json({
            "proto": 1,
            "job_id": "indo-u0-bad",
            "brand": "Indo Brand",
            "brand_id": indo["brand_id"],
            "user": 0,
            "proxy_id": "some-proxy",
            "profile_id": "prof-indo",
            "platform": "tiktok",
            "day_index": 1,
            "targets": {"watch_time_s": 20},
        })


@pytest.mark.parametrize("platform", ["tiktok", "instagram", "youtube"])
def test_account_guard_passes_on_exact_handle_and_emits_guard_ok(platform: str, tmp_path: Path) -> None:
    spec = _vtubers_spec(platform)
    phone = FakePhone(guard=fake_warmup_guard())
    phone.switch_user(11)
    screen = FakeWarmupScreen(spec)
    events: list[dict[str, Any]] = []
    outbox = tmp_path / "outbox.jsonl"
    sink = WarmupBridgeSink(
        BridgeClient("", "", outbox_path=outbox),
        brand_id=spec.brand_id,
        user=spec.user,
        app=platform,
        job_id=spec.job_id,
    )
    driver = WarmupSessionDriver(spec, phone, screen, events.append, sleep=lambda _s: None, bridge_sink=sink)
    cls = {"tiktok": TikTokWarmup, "instagram": InstagramWarmup, "youtube": YouTubeWarmup}[platform]
    worker = cls(driver)
    worker.poster._open = lambda: None

    res = worker.run()
    assert res.ok is True
    assert any(ev.get("t") == "guard_ok" for ev in events)
    assert not any(ev.get("t") == "guard_fail" for ev in events)
    queued = [json.loads(ln) for ln in outbox.read_text(encoding="utf-8").splitlines() if ln.strip()]
    assert any(ev["kind"] == "guard_ok" for ev in queued)


@pytest.mark.parametrize("platform", ["tiktok", "instagram", "youtube"])
def test_account_guard_wrong_account_fails_closed_with_zero_feed_or_write_actions(platform: str, tmp_path: Path) -> None:
    spec = _vtubers_spec(platform)
    phone = FakePhone(guard=fake_warmup_guard())
    phone.switch_user(11)
    screen = FakeWarmupScreen(spec)
    events: list[dict[str, Any]] = []
    outbox = tmp_path / "outbox.jsonl"
    sink = WarmupBridgeSink(
        BridgeClient("", "", outbox_path=outbox),
        brand_id=spec.brand_id,
        user=spec.user,
        app=platform,
        job_id=spec.job_id,
    )
    driver = WarmupSessionDriver(spec, phone, screen, events.append, sleep=lambda _s: None, bridge_sink=sink)
    cls = {"tiktok": TikTokWarmup, "instagram": InstagramWarmup, "youtube": YouTubeWarmup}[platform]
    worker = cls(driver)
    worker.poster._open = lambda: None

    # Simulate another brand's account signed into the app!
    if platform == "youtube":
        worker._read_you_channel_and_handle = lambda: ("Speed Clips", "@speedexpediacli")  # type: ignore[method-assign]
    else:
        worker.poster._handle = lambda *_a, **_k: "@speedexpediacli"  # type: ignore[method-assign]

    # Assert feed loop and search are NEVER entered!
    called_feed = []
    for attr in ("_feed_loop", "_reels_loop", "_shorts_loop", "_search_steer", "_run_seed_phase"):
        if hasattr(worker, attr):
            setattr(worker, attr, lambda *_a, _name=attr, **_k: called_feed.append(_name))

    with pytest.raises(NonRecoverableStop) as exc_info:
        worker.run()

    assert exc_info.value.kind == "wrong_account"
    assert called_feed == []
    assert driver.videos_seen == 0
    assert driver.likes == 0
    assert driver.follows == 0
    assert driver.subscribes == 0
    assert any(ev.get("t") == "guard_fail" and ev.get("reason") == "wrong_account" for ev in events)
    queued = [json.loads(ln) for ln in outbox.read_text(encoding="utf-8").splitlines() if ln.strip()]
    assert any(ev["kind"] == "guard_fail" and ev["data"]["actual"] == "speedexpediacli" for ev in queued)


@pytest.mark.parametrize("platform", ["tiktok", "instagram", "youtube"])
def test_account_guard_unreadable_handle_fails_closed(platform: str) -> None:
    spec = _vtubers_spec(platform)
    phone = FakePhone(guard=fake_warmup_guard())
    phone.switch_user(11)
    screen = FakeWarmupScreen(spec)
    events: list[dict[str, Any]] = []
    driver = WarmupSessionDriver(spec, phone, screen, events.append, sleep=lambda _s: None)
    cls = {"tiktok": TikTokWarmup, "instagram": InstagramWarmup, "youtube": YouTubeWarmup}[platform]
    worker = cls(driver)
    worker.poster._open = lambda: None

    if platform == "youtube":
        worker._read_you_channel_and_handle = lambda: ("Channel Only", None)  # type: ignore[method-assign]
    else:
        worker.poster._handle = lambda *_a, **_k: None  # type: ignore[method-assign]

    with pytest.raises(NonRecoverableStop) as exc_info:
        worker.run()
    assert exc_info.value.kind == "wrong_account"
    assert any(ev.get("t") == "guard_fail" and ev.get("reason") == "unreadable_handle" for ev in events)


def test_account_guard_wrong_active_android_user_fails_closed() -> None:
    spec = _vtubers_spec("tiktok")
    phone = FakePhone(guard=fake_warmup_guard())
    phone.switch_user(10)  # active user 10, job expects user 11!
    screen = FakeWarmupScreen(spec)
    events: list[dict[str, Any]] = []
    driver = WarmupSessionDriver(spec, phone, screen, events.append, sleep=lambda _s: None)
    worker = TikTokWarmup(driver)
    worker.poster._open = lambda: None

    with pytest.raises(NonRecoverableStop) as exc_info:
        worker.run()
    assert "active user is 10" in str(exc_info.value)
    assert any(ev.get("t") == "guard_fail" and ev.get("reason") == "wrong_android_user" for ev in events)


def test_cmd_warmup_fake_emits_session_start_guard_ok_and_session_end_to_outbox(monkeypatch, tmp_path: Path, capsys) -> None:
    data_dir = tmp_path / "data"
    spec_path = tmp_path / "warmup.json"
    spec_path.write_text(json.dumps({
        "proto": 1,
        "job_id": "cli-guard-tt",
        "brand": "vtubers Clips",
        "brand_id": "a3fbbea9b9fb493bb1473577aa94ad95",
        "user": 11,
        "proxy_id": "dbe4201d-8721-48e2-8488-e1c09ab59f3a",
        "profile_id": "prof-tt",
        "platform": "tiktok",
        "account_handle": "vtubersclips70",
        "day_index": 1,
        "targets": {"watch_time_s": 12, "likes": 0, "saves": 0, "follows": 0, "comments": 0},
        "search_queries": ["vtuber clips"],
        "niche_keywords": ["vtuber"],
        "test_mode": True,
    }), encoding="utf-8")

    monkeypatch.setattr("robotapp.config.Settings.load", classmethod(lambda cls: cls(data_dir=data_dir)))
    monkeypatch.setattr(cli, "require_window", lambda _m="post": None)
    rc = cli.main(["--fake", "warmup", "--file", str(spec_path)])
    assert rc == cli.EXIT_OK
    outbox = data_dir / "bridge_outbox.jsonl"
    assert outbox.is_file()
    queued = [json.loads(ln) for ln in outbox.read_text(encoding="utf-8").splitlines() if ln.strip()]
    kinds = [ev["kind"] for ev in queued]
    assert kinds[0] == "session_start"
    assert "guard_ok" in kinds
    assert kinds[-1] == "session_end"
    assert queued[-1]["data"]["outcome"] == "done"

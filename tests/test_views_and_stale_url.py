"""Tests for A4 (P2 + P8): stale URL rejection and fixed Instagram views reader."""

from __future__ import annotations

from pathlib import Path

from robotapp import sitting as sm
from robotapp import views as views_mod
from robotapp.fake import FakePhone, fake_guard
from robotapp.journal import Journal
from robotapp.post.base import POSTED, UNSURE, PostResult, url_matches_platform
from robotapp.post.tiktok import TikTokPoster
from robotapp.sitting import Sitting
from robotapp.ui import Element


def _el(text: str = "", desc: str = "", rid: str = "", bounds=(0, 0, 100, 100), clickable: bool = False) -> Element:
    return Element(text=text, desc=desc, resource_id=rid, bounds=bounds, clickable=clickable)


def test_tiktok_clipboard_rejects_stale_youtube_url(tmp_path: Path, monkeypatch) -> None:
    """P2/B2: YouTube's URL left in the owner clipboard must never be returned as TikTok's link."""
    class _StaleClipboardScreen:
        def clipboard(self):
            return "https://youtube.com/shorts/staleYT123"

        def elements(self):
            return []

        def focused_text(self):
            return "https://youtube.com/shorts/staleYT123"

        def press_back(self):
            pass

    phone = FakePhone(guard=fake_guard())
    j = Journal(tmp_path / "robot.db")
    j.start_job("j1", "post")
    poster = TikTokPoster(phone, _StaleClipboardScreen(), j, "j1", user=0)
    monkeypatch.setattr(poster, "_paste_into_search", lambda: None)
    assert poster._clipboard() is None
    j.close()


def test_sitting_discards_wrong_platform_and_duplicate_urls(tmp_path: Path, monkeypatch) -> None:
    """Never carry a URL from YouTube into TikTok's `done` event inside the same sitting."""
    yt_url = "https://youtube.com/shorts/abc12345"

    class _FakeYtPoster:
        def __init__(self, *a, **k): pass
        def post(self, spec, dry_run=False):
            return PostResult(spec.upload_id, spec.platform, POSTED, url=yt_url)

    class _LeakyTtPoster:
        def __init__(self, *a, **k): pass
        def post(self, spec, dry_run=False):
            return PostResult(spec.upload_id, spec.platform, POSTED, url=yt_url)

    class _Journal:
        def start_job(self, *a, **k): pass
        def set_state(self, *a, **k): pass

    class _Phone:
        def shell(self, *a, **k): return ""

    monkeypatch.setattr(sm, "YouTubePoster", _FakeYtPoster)
    monkeypatch.setattr(sm, "TikTokPoster", _LeakyTtPoster)
    monkeypatch.setattr(sm, "post_allowed", lambda: True)
    monkeypatch.setattr(sm, "tiktok_package", lambda user: "com.ss.android.ugc.trill")
    monkeypatch.setattr(sm, "hold", lambda *a, **k: "off")

    s = Sitting.from_json({
        "proto": 1,
        "job_id": "j-g2g",
        "brand": "g2g",
        "user": 0,
        "posts": [
            {"upload_id": "u-yt", "platform": "youtube", "video": str(tmp_path / "missing.mp4")},
            {"upload_id": "u-tt", "platform": "tiktok", "video": str(tmp_path / "missing.mp4")},
        ],
    })
    events: list[dict] = []
    results = sm.run(s, _Phone(), None, _Journal(), None, events.append)
    assert results[0].outcome == POSTED and results[0].url == yt_url
    assert results[1].outcome == UNSURE and results[1].url is None
    done_events = [e for e in events if e.get("t") == "done"]
    assert done_events[1].get("url") is None
    assert url_matches_platform("tiktok", yt_url) is False
    assert url_matches_platform("tiktok", "https://www.tiktok.com/@u/video/123") is True


def test_views_parse_count_and_skip_pinned_and_systemui() -> None:
    assert views_mod.parse_count("Reel by timmyclips92. 142 views") == 142
    assert views_mod.parse_count("1.2K plays") == 1200
    assert views_mod.parse_count("View count: 3,450") == 3450
    assert views_mod.parse_count("0 views") == 0
    assert views_mod.parse_count("54 followers") is None

    elements = [
        _el("99", rid="com.android.systemui:id/battery", bounds=(900, 1200, 980, 1250)),
        _el("Pinned", bounds=(10, 1020, 120, 1080)),
        _el("", desc="Reel by user, 9,999 views", bounds=(0, 1000, 350, 1500)),
        _el("", desc="Reel by user, 164 views", bounds=(360, 1000, 710, 1500)),
        _el("", desc="Reel by user, 123 views", bounds=(720, 1000, 1070, 1500)),
    ]
    assert views_mod._numbers_on_tiles(elements, 2400) == [164, 123]


def test_read_views_instagram_clears_chooser_and_polls_reels_grid(monkeypatch) -> None:
    monkeypatch.setattr(views_mod.time, "sleep", lambda s: None)

    class _Phone:
        serial = "fake"
        def start_app(self, pkg, user=0): return ""
        def shell(self, cmd, timeout=60): return ""

    state = {"step": "chooser", "reels_polls": 0}
    reels_tab = _el("", desc="Reels tab", bounds=(360, 900, 720, 980), clickable=True)
    profile_nav = _el("", desc="Profile", bounds=(864, 2200, 1080, 2340), clickable=True)
    cont_btn = _el("Continue", bounds=(100, 1400, 980, 1520), clickable=True)

    class _Screen:
        def size(self): return (1080, 2400)

        def elements(self):
            if state["step"] == "chooser":
                return [_el("timmyclips92"), cont_btn, _el("Use another profile")]
            if state["step"] == "home":
                return [_el("For you"), profile_nav]
            if state["step"] == "profile":
                return [_el("Edit profile"), _el("Posts"), reels_tab, profile_nav]
            state["reels_polls"] += 1
            if state["reels_polls"] < 2:
                return [_el("Edit profile"), reels_tab]  # grid still loading over slow VPN
            return [_el("Edit profile"), reels_tab, _el("", desc="Reel by timmyclips92, 158 views", bounds=(10, 1200, 350, 1700))]

        def tap(self, el):
            if el is cont_btn:
                state["step"] = "home"
            elif el is profile_nav:
                state["step"] = "profile"
            elif el is reels_tab:
                state["step"] = "reels"

    assert views_mod.read_views(_Phone(), _Screen(), "instagram", 12) == 158

from pathlib import Path
from types import SimpleNamespace

import pytest

from robotapp.ui import Element
from robotapp.warmup import seed_steer
from robotapp.warmup.creators import niche_terms, platform_seed_allowlist, seed_creators
from robotapp.warmup.nichebench import S11_NAME, load_dump
from robotapp.warmup.replay_screen import load_xml_elements
from robotapp.warmup.seedbench import FROZEN_VTUBERS_TERMS
from robotapp.warmup.seed_steer import (
    MAX_SEED_PHASE_S,
    SeedTarget,
    is_real_video_player,
    pick_seed_targets,
    recent_seeded_handles,
    record_seeded_handle,
    run_seed_phase,
    seed_watch_budget_s,
    verify_allowlisted_handle,
)


BRAND = "a3fbbea9"
FIXTURES = Path(__file__).parent / "fixtures" / "warmup_search"
_S11_CANDIDATES = (
    Path(__file__).resolve().parents[1] / "data" / S11_NAME,
    Path(__file__).resolve().parents[2] / "RobotApp" / "data" / S11_NAME,
)
S11 = next((path for path in _S11_CANDIDATES if path.is_dir()), _S11_CANDIDATES[0])


def test_platform_rosters_preserve_frozen_niche():
    assert niche_terms(BRAND) == set(FROZEN_VTUBERS_TERMS)
    assert seed_creators("vtubers Clips")[0]["role"] == "main"
    ig = platform_seed_allowlist(BRAND, "ig")
    tt = platform_seed_allowlist(BRAND, "tt")
    yt = platform_seed_allowlist(BRAND, "yt")

    assert len(ig.keys() - {"hololive_official"}) == 21
    assert "yukihanalamy_hololive" not in ig
    assert len(tt) == 22
    assert len(yt) == 34
    assert all(entry["verified_title"] for entry in yt.values())
    assert yt["hololiveenglish"] == {
        "name": "hololive English", "handle": "hololiveEnglish",
        "verified_title": "hololive English", "role": "related",
    }
    assert tt["oll13k"]["name"] == "Kureiji Ollie"
    assert platform_seed_allowlist("unknown", "instagram") == {}


def test_ranked_targets_keep_alternate_titles_and_replay_fallback():
    youtube = pick_seed_targets("vtubers", "youtube")
    hololive = youtube[0]
    assert hololive.query == hololive.handle == "hololive"
    assert hololive.verified_title == "hololive ホロライブ - VTuber Group"
    assert hololive.title_for("hololiveEnglish") == "hololive English"
    assert hololive.title_for("@hololiveIndonesia") == "hololive Indonesia"
    assert hololive.title_for("@hololiveenglish_fan") == ""
    assert hololive.alternate_handles == ("hololiveenglish",)
    assert hololive.all_handles() == ("hololive", "hololiveenglish", "hololiveindonesia")
    live = pick_seed_targets("vtubers", "youtube", recent_handles=set())[0]
    assert live.alternate_handles == ("hololiveenglish", "hololiveindonesia")

    instagram = pick_seed_targets(BRAND, "instagram")
    assert instagram[0].handle == "hololiveproduction_en"
    assert instagram[0].alternate_handles[-1] == "hololive_official"
    assert all(target.handle != "hololive_official" for target in instagram)

    tiktok = pick_seed_targets(BRAND, "tiktok")
    assert [target.handle for target in tiktok[:2]] == ["suisei_hosimati_hololive", "hololive_official"]
    remaining = pick_seed_targets(BRAND, "tiktok", used_handles={"@Suisei_Hosimati_Hololive"})
    assert remaining == tiktok[1:]


@pytest.mark.parametrize("actual", [
    "", "\ufffc", "hololive_official_fan", "fake_hololive_official", "hololive.official",
    "hololive_officiаl", "KoboKanaeru", "https://example.test/@hololive_official",
    "@hololive_official · 100 followers", "hololive_en",
])
def test_verify_rejects_unlisted_handles_and_lookalikes(actual):
    target = SeedTarget("hololive", "hololive_official", alternate_handles=("kobokanaeru",))
    assert verify_allowlisted_handle(actual, target) == ""


def test_verify_accepts_exact_primary_and_alternate_with_accessibility_marks():
    target = SeedTarget("hololive", "hololive_official", alternate_handles=("kobokanaeru",))
    assert verify_allowlisted_handle("\u200e@Hololive_Official\ufffc\u2069", target) == "hololive_official"
    assert verify_allowlisted_handle("\u2067@KoboKanaeru\u2069", target, allowlist={"@KoboKanaeru"}) == "kobokanaeru"
    assert verify_allowlisted_handle("@KoboKanaeru", target, allowlist={"hololive_official"}) == ""


def test_recent_ledger_is_app_specific_and_keeps_most_recent_distinct_handles(tmp_path):
    ledger = tmp_path / "recent_seeds.json"
    ledger.write_text("{bad json", encoding="utf-8")
    assert recent_seeded_handles("tt", ledger_path=ledger) == set()
    record_seeded_handle("tt", " @Hololive_Official\ufffc", ledger_path=ledger)
    record_seeded_handle("ig", "kureijiollie", ledger_path=ledger)
    record_seeded_handle("tiktok", "suisei_hosimati_hololive", ledger_path=ledger)
    record_seeded_handle("tiktok", "hololive_official", ledger_path=ledger)
    assert set(tmp_path.iterdir()) == {ledger}
    assert recent_seeded_handles("tiktok", ledger_path=ledger, limit=1) == {"hololive_official"}
    assert recent_seeded_handles("tt", ledger_path=ledger) == {"hololive_official", "suisei_hosimati_hololive"}
    assert recent_seeded_handles("ig", ledger_path=ledger) == {"kureijiollie"}
    assert recent_seeded_handles("yt", ledger_path=ledger) == set()
    assert recent_seeded_handles("tt", ledger_path=ledger, limit=0) == set()


def test_recent_handles_move_behind_fresh_and_stay_available_as_fallback():
    original = pick_seed_targets(BRAND, "youtube", recent_handles=set())
    recent = {"hololive", "hololiveindonesia"}
    rotated = pick_seed_targets(BRAND, "youtube", recent_handles=recent)
    assert rotated[0].handle == "hololiveenglish"
    assert [target.handle for target in rotated[-2:]] == ["hololive", "hololiveindonesia"]
    assert rotated[-2].title_for("hololiveEnglish") == "hololive English"

    alternate_recent = pick_seed_targets(BRAND, "youtube", recent_handles={"@hololiveEnglish"})
    assert alternate_recent[0].all_handles() == ("hololive", "hololiveindonesia")
    assert alternate_recent[-1].handle == "hololiveenglish"
    all_recent = {target.handle for target in original}
    assert pick_seed_targets(BRAND, "youtube", recent_handles=all_recent) == original


def seed_driver(app, *, ledger=None, serial="fake:5555"):
    return SimpleNamespace(
        phone=SimpleNamespace(serial=serial),
        spec=SimpleNamespace(platform=app, targets={"watch_time_s": 600}, own_handles=set(), account_handle=""),
        clock=lambda: 0.0, watch_s=0.0, brand_ref=lambda: BRAND,
        search_ledger_path=ledger, wall_clock=lambda: None,
        emit=lambda event: None,
    )


@pytest.mark.parametrize("explicit_ledger", [True, False])
def test_separate_seed_phases_rotate_verified_handles(tmp_path, monkeypatch, explicit_ledger):
    monkeypatch.setattr(seed_steer, "Settings", lambda: SimpleNamespace(data_dir=tmp_path))
    ledger = tmp_path / "sst-tmp" / "live_search_ledger.json" if explicit_ledger else None
    serial = "fake:5555" if explicit_ledger else "test-device"
    first = seed_driver("instagram", ledger=ledger, serial=serial)
    next_session = seed_driver("instagram", ledger=ledger, serial=serial)

    first_attempted: set[str] = set()
    assert run_seed_phase(first, lambda target, **kwargs: "@KureijiOllie\ufffc", first_attempted)
    assert first_attempted == {"kureijiollie"}
    attempted = set()
    assert run_seed_phase(next_session, lambda target, **kwargs: True, attempted)
    assert attempted == {"hololiveproduction_en"}
    assert recent_seeded_handles("ig") == {"hololiveproduction_en", "kureijiollie"}


def test_fake_driver_skips_default_seed_ledger(tmp_path, monkeypatch):
    monkeypatch.setattr(seed_steer, "Settings", lambda: SimpleNamespace(data_dir=tmp_path))
    for _ in range(2):
        attempted = set()
        assert run_seed_phase(seed_driver("tiktok"), lambda target, **kwargs: True, attempted)
        assert attempted == {"suisei_hosimati_hololive"}
    assert not (tmp_path / "sst-tmp").exists()


def test_seed_watch_budget_respects_target_remaining_and_hard_cap():
    assert seed_watch_budget_s(1200) == MAX_SEED_PHASE_S
    assert seed_watch_budget_s(600, watched_s=480) == 30
    assert seed_watch_budget_s(600, watched_s=520) == 0
    assert seed_watch_budget_s(200, watched_s=30) == 140
    assert seed_watch_budget_s(100, target_niche_share=0.9, max_phase_s=40) == 40
    assert seed_watch_budget_s(100, watched_s=90, target_niche_share=1.2) == 10
    assert seed_watch_budget_s(0) == 0


@pytest.mark.parametrize(("app", "path", "expected"), [
    ("tiktok", "tt_foryou.xml", True),
    ("tiktok", "tt_creator_profile_hololive_1.xml", False),
    ("youtube", "yt_shorts_live.xml", True),
    ("youtube", "yt_channel_hololive_live.xml", False),
    ("youtube", "yt_results_hololive_live.xml", False),
    ("instagram", "reconstructed/ig_creator_profile_hololive.xml", False),
    ("instagram", "reconstructed/ig_creator_reels_hololive.xml", False),
])
def test_player_against_saved_xml(app, path, expected):
    assert is_real_video_player(app, load_xml_elements(FIXTURES / path)) is expected


@pytest.mark.parametrize(("path", "expected"), [
    ("ig-feed-s11d/read-002.json", True),
    ("ig-feed-s11d/read-001.json", False),
    ("ig-seed-s11c/ig-after-profile.json", False),
])
def test_instagram_player_against_s11_capture(path, expected):
    dump = S11 / path
    if not dump.is_file():
        pytest.skip("S11 Instagram capture is not present in this checkout")
    elements = load_dump(dump)
    assert elements
    assert is_real_video_player("instagram", elements) is expected


def test_instagram_requires_reel_surface_and_actions():
    surface = Element(
        resource_id="com.instagram.android:id/clips_media_component",
        desc="Reel by creator. Double tap to play or pause.",
    )
    author = Element(resource_id="com.instagram.android:id/clips_author_username", text="creator")
    assert is_real_video_player("ig", [surface, author])
    assert not is_real_video_player("ig", [surface])
    assert not is_real_video_player("ig", [author, Element(desc="Loading…")])
    assert not is_real_video_player("ig", [author, Element(desc="Pause")])
    assert not is_real_video_player("ig", [surface, author, Element(desc="Instagram Home Feed")])
    assert not is_real_video_player("ig", [surface, author, Element(desc="Sponsored")])
    assert not is_real_video_player("ig", [surface, author, Element(resource_id="com.instagram.android:id/profile_tab_icon_view")])


@pytest.mark.parametrize("extra", [
    [Element(text="Sponsored")],
    [Element(text="Ad 1 of 2")],
    [Element(text="Tap to watch LIVE")],
    [Element(desc="Send a gift")],
    [Element(text="Photo mode")],
    [Element(desc="Videos"), Element(desc="Reposted videos")],
    [Element(resource_id="com.zhiliaoapp.musically:id/tf5")],
])
def test_tiktok_rejects_non_video_surfaces_even_with_player_chrome(extra):
    player = Element(resource_id="com.zhiliaoapp.musically:id/long_press_layout", desc="Video")
    action = Element(desc="Read or add comments. 200 comments")
    assert is_real_video_player("tt", [player, action])
    assert not is_real_video_player("tt", [player])
    assert not is_real_video_player("tt", [action])
    assert not is_real_video_player("tt", [player, action, *extra])


def test_youtube_requires_pause_on_correct_player_and_rejects_preroll():
    player = Element(resource_id="com.google.android.youtube:id/play_pause_button", desc="Pause video")
    assert is_real_video_player("yt", [player], long_form=True)
    assert not is_real_video_player("yt", [player])
    assert not is_real_video_player("yt", [player, Element(text="Skip Ads")], long_form=True)
    paused = Element(resource_id=player.resource_id, desc="Play video")
    assert not is_real_video_player("yt", [paused], long_form=True)
    assert not is_real_video_player("yt", [Element(desc="Pause video")], long_form=True)
    assert not is_real_video_player("yt", [], long_form=True)


def _youtube_player_elements(*ids: str) -> list[Element]:
    return [Element(resource_id=f"com.google.android.youtube:id/{name}") for name in ids]


_SHORTS_CONTAINERS = ("reel_watch_player", "reel_player_overlay_root", "reel_time_bar")


@pytest.mark.parametrize(("containers", "descs", "expected"), [
    pytest.param(_SHORTS_CONTAINERS, (
        "Tap to watch live", "Subscribe to @PebbleSonaa.",
        "like this video along with 5 thousand other people", "Remix",
    ), True, id="r1-0046-live-avatar-ring"),
    pytest.param(_SHORTS_CONTAINERS, (
        "Go to channel @landonrayford", "Subscribe to @landonrayford.",
        "like this video along with 329 other people", "Remix this Short along with 634 thousand other remixes",
    ), True, id="r1-0047-organic-short"),
    pytest.param(_SHORTS_CONTAINERS, (), False, id="r1-0051-transition"),
    pytest.param(_SHORTS_CONTAINERS, (
        "Adobe Firefly\nAd", "like this video along with 493 other people",
    ), False, id="r1-0052-ad-without-channel"),
    pytest.param(_SHORTS_CONTAINERS, (
        "Netlify\nAd", "like this video along with 904 other people",
        "I'm not interested in this ad.", "I'm interested in this ad.",
    ), False, id="r1-0059-ad-feedback"),
    pytest.param(("reel_time_bar",), (
        "Image attachment", "Go to channel Its_Eniix", "Subscribe to Its_Eniix.",
        "like this video along with 39 thousand other people",
    ), False, id="r1-0072-community-post"),
    pytest.param(("reel_watch_player", "reel_time_bar", "immersive_live_preview_player"), (
        "Tap to watch live", "250 watching",
    ), False, id="r1-0079-live-preview"),
])
def test_youtube_shorts_against_r1_capture(containers, descs, expected):
    elements = _youtube_player_elements(*containers) + [Element(desc=label) for label in descs]
    assert is_real_video_player("youtube", elements) is expected


@pytest.mark.parametrize("blocker", [
    *_youtube_player_elements(
        "immersive_live_preview_player", "reel_playback_loading_spinner", "search_query", "search_edit_text",
    ),
    Element(desc="Image attachment"),
    Element(text="Please wait"),
    Element(desc="I'm not interested in this ad."),
    Element(desc="I'm interested in this ad."),
    Element(resource_id="com.google.android.youtube:id/reel_play_pause_button", desc="Play video"),
    Element(resource_id="com.google.android.youtube:id/reel_play_pause_button", desc="Pause video", enabled=False),
])
def test_youtube_shorts_container_fallback_respects_blockers(blocker):
    elements = _youtube_player_elements(*_SHORTS_CONTAINERS)
    elements.extend([Element(desc="View 123 comments"), Element(desc="Channel @example")])
    assert is_real_video_player("youtube", elements)
    assert not is_real_video_player("youtube", [*elements, blocker])


@pytest.mark.parametrize("missing", _SHORTS_CONTAINERS)
def test_youtube_shorts_requires_all_containers(missing):
    elements = _youtube_player_elements(*(name for name in _SHORTS_CONTAINERS if name != missing))
    assert not is_real_video_player("youtube", [*elements, Element(desc="Remix")])


@pytest.mark.parametrize("blocker", [
    Element(resource_id="com.google.android.youtube:id/immersive_live_preview_player"),
    Element(resource_id="com.google.android.youtube:id/reel_playback_loading_spinner"),
    Element(resource_id="com.google.android.youtube:id/search_query"),
    Element(desc="Image attachment"),
    Element(text="Please wait"),
])
def test_youtube_pause_button_never_overrides_blockers(blocker):
    elements = _youtube_player_elements(*_SHORTS_CONTAINERS) + [
        Element(resource_id="com.google.android.youtube:id/reel_play_pause_button", desc="Pause video"),
        Element(desc="Remix"), Element(desc="Go to channel @example"),
        blocker,
    ]
    assert not is_real_video_player("youtube", elements)

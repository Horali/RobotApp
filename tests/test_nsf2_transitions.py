"""Offline red regression tests for invalid capture transitions in tools/nsf2_replay.py.

Each capture fixture uses small, faithful UI frames whose labels and resource ids match
the real Android screens observed in the 2026-12-15 vtubers probe captures.
No live phone, adb, network, or production code is touched.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
TOOLS_DIR = ROOT / "tools"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import nsf2_replay as nr
from robotapp.ui import Element
from robotapp.warmup.replay_screen import SimClock


def _el(
    text: str = "",
    desc: str = "",
    rid: str = "",
    bounds: tuple[int, int, int, int] = (0, 0, 200, 100),
    *,
    clickable: bool = True,
    selected: bool = False,
) -> Element:
    return Element(
        text=text,
        desc=desc,
        resource_id=rid,
        bounds=bounds,
        clickable=clickable,
        enabled=True,
        selected=selected,
    )


def _dump_els(path: Path, elements: list[Element]) -> None:
    rows = [
        {
            "text": e.text,
            "desc": e.desc,
            "resource_id": e.resource_id,
            "bounds": list(e.bounds),
            "enabled": e.enabled,
            "clickable": e.clickable,
            "selected": e.selected,
            "checked": e.checked,
        }
        for e in elements
    ]
    path.write_text(json.dumps(rows), encoding="utf-8")


def _capture(tmp_path: Path, name: str, frames: list[list[Element]], events: list[dict]) -> nr.CapturedSessionIndex:
    cap = tmp_path / name
    cap.mkdir(parents=True)
    (cap / "events.json").write_text(json.dumps(events), encoding="utf-8")
    for index, elements in enumerate(frames, 1):
        _dump_els(cap / f"screen-{index:04d}.json", elements)
    return nr.index_probe_capture(cap, "unit")


def _tap_named(screen: nr.CaptureSessionScreen, label: str) -> None:
    element = next(e for e in screen.elements() if e.says(label))
    screen.tap(element)


def _ig_profile_fixture(tmp_path: Path) -> tuple[nr.CapturedSessionIndex, str, str]:
    results = [
        _el(text="Kobo Kanaeru", rid="com.instagram.android:id/action_bar_search_edit_text", bounds=(168, 129, 1020, 261)),
        _el(text="For you", bounds=(84, 299, 212, 347), clickable=False, selected=False),
        _el(text="Accounts", bounds=(308, 299, 472, 347), clickable=False, selected=True),
        _el(rid="com.instagram.android:id/row_search_user_container", bounds=(3, 399, 1079, 573)),
        _el(text="kobokanaeru", rid="com.instagram.android:id/row_search_user_username", bounds=(243, 433, 495, 486), clickable=False),
        _el(text="Follow", desc="Follow kobokanaeru", rid="com.instagram.android:id/row_search_user_follow_button", bounds=(743, 438, 1031, 534)),
        _el(rid="com.instagram.android:id/row_search_user_container", bounds=(3, 576, 1079, 750)),
        _el(text="kobo.naeru", rid="com.instagram.android:id/row_search_user_username", bounds=(243, 613, 462, 666), clickable=False),
        _el(text="Follow", desc="Follow kobo.naeru", rid="com.instagram.android:id/row_search_user_follow_button", bounds=(743, 615, 1031, 711)),
    ]
    profile = [
        _el(text="kobokanaeru", rid="com.instagram.android:id/action_bar_title", bounds=(192, 108, 600, 276), clickable=False),
        _el(desc="Grid view", rid="com.instagram.android:id/profile_tab_icon_view", bounds=(0, 1421, 270, 1565), selected=True),
        _el(desc="Reel by Kobo Kanaeru at row 1, column 2", rid="com.instagram.android:id/image_button", bounds=(362, 1566, 718, 2041)),
    ]
    events = [
        {"t": "search", "query": "Kobo Kanaeru", "ok": True},
        {"t": "seed_profile", "app": "instagram", "expected": "kobokanaeru", "actual": "kobokanaeru", "ok": True, "wrong_profile": False},
    ]
    session = _capture(tmp_path, "20261215-160000-000001-instagram-profile_rows", [results, profile], events)
    return session, "kobokanaeru", "kobo.naeru"


def _tt_profile_fixture(tmp_path: Path) -> tuple[nr.CapturedSessionIndex, str, str]:
    results = [
        _el(text="hololive", rid="com.zhiliaoapp.musically:id/i3_", bounds=(138, 126, 936, 246)),
        _el(text="Top", bounds=(288, 264, 444, 384), clickable=True, selected=False),
        _el(text="Users", bounds=(444, 264, 625, 384), clickable=False, selected=True),
        _el(text="suisei_hosimati_hololive", rid="com.zhiliaoapp.musically:id/tv_username", bounds=(258, 442, 732, 499), clickable=False),
        _el(text="星街すいせい(本物)", rid="com.zhiliaoapp.musically:id/tv_aweme_id", bounds=(258, 499, 732, 547), clickable=False),
        _el(text="hololive_official", rid="com.zhiliaoapp.musically:id/tv_username", bounds=(258, 664, 591, 721), clickable=False),
        _el(text="hololive production", rid="com.zhiliaoapp.musically:id/tv_aweme_id", bounds=(258, 721, 732, 769), clickable=False),
    ]
    profile = [
        _el(text="hololive production", bounds=(36, 292, 688, 376), clickable=False),
        _el(text="@hololive_official", rid="com.zhiliaoapp.musically:id/ta5", bounds=(36, 382, 382, 427), clickable=False),
        _el(text="Videos", bounds=(294, 1029, 540, 1149), selected=True),
    ]
    events = [
        {"t": "search", "query": "hololive", "ok": True},
        {
            "t": "seed_profile",
            "app": "tiktok",
            "expected": "hololive_official",
            "actual": "@hololive_official",
            "ok": True,
            "wrong_profile": False,
            "display_name": "hololive production",
        },
    ]
    session = _capture(tmp_path, "20261215-160000-000002-tiktok-profile_rows", [results, profile], events)
    return session, "hololive_official", "suisei_hosimati_hololive"


def _yt_profile_fixture(tmp_path: Path) -> tuple[nr.CapturedSessionIndex, str, str]:
    results = [
        _el(desc="Navigate up", bounds=(0, 108, 168, 252)),
        _el(text="hololive", rid="com.google.android.youtube:id/search_query", bounds=(168, 132, 672, 228)),
        _el(desc="More options", bounds=(960, 108, 1080, 252)),
        _el(desc="Go to channel Ahoy VTuber Ch.", bounds=(36, 300, 900, 460), clickable=True),
        _el(desc="Go to channel hololive English", bounds=(36, 520, 900, 680), clickable=True),
    ]
    profile = [
        _el(desc="Navigate up", bounds=(0, 108, 168, 252)),
        _el(desc="Ahoy VTuber Ch.", bounds=(177, 534, 904, 648), clickable=False),
        _el(desc="@ahoyvtuber", bounds=(240, 660, 620, 714), clickable=False),
        _el(desc="Subscribe to Ahoy VTuber Ch..", rid="com.google.android.youtube:id/subscribe_button", bounds=(48, 756, 1032, 876)),
        _el(desc="Home", rid="com.google.android.youtube:id/tabs_bar_text_tab_view", bounds=(48, 1157, 192, 1301), selected=False),
        _el(desc="Videos", rid="com.google.android.youtube:id/tabs_bar_text_tab_view", bounds=(192, 1157, 412, 1301), selected=False),
        _el(desc="Shorts", rid="com.google.android.youtube:id/tabs_bar_text_tab_view", bounds=(412, 1157, 628, 1301), selected=False),
        _el(desc="Home", bounds=(0, 2196, 270, 2340), selected=True),
        _el(desc="Shorts", bounds=(270, 2196, 540, 2340), selected=False),
        _el(desc="You", bounds=(810, 2196, 1080, 2340), selected=False),
    ]
    events = [
        {"t": "search", "query": "hololive", "ok": True},
        {
            "t": "seed_profile",
            "app": "youtube",
            "expected": "ahoyvtuber",
            "actual": "ahoyvtuber",
            "ok": True,
            "wrong_profile": False,
            "display_name": "Ahoy VTuber Ch.",
        },
    ]
    session = _capture(tmp_path, "20261215-160000-000003-youtube-profile_rows", [results, profile], events)
    return session, "Go to channel Ahoy VTuber Ch.", "Go to channel hololive English"


def _yt_results_frame() -> list[Element]:
    return [
        _el(desc="Navigate up", bounds=(0, 108, 168, 252)),
        _el(text="hololive", rid="com.google.android.youtube:id/search_query", bounds=(168, 132, 672, 228)),
        _el(desc="Clear", rid="com.google.android.youtube:id/search_clear", bounds=(672, 108, 816, 252)),
        _el(desc="More options", bounds=(960, 108, 1080, 252)),
        _el(desc="IRyS Reveals This IRL Fact Before She Joined Holo [Hololive] - 54 seconds - Go to channel Ahoy VTuber Ch. - play video", bounds=(0, 252, 1080, 1075)),
        _el(desc="Home", bounds=(0, 2196, 270, 2340), selected=True),
        _el(desc="Shorts", bounds=(270, 2196, 540, 2340), selected=False),
        _el(desc="You", bounds=(810, 2196, 1080, 2340), selected=False),
    ]


def _yt_filter_menu_frame() -> list[Element]:
    return [
        _el(text="Search filters", rid="com.google.android.youtube:id/title", bounds=(528, 147, 1020, 212)),
        _el(text="Help & feedback", rid="com.google.android.youtube:id/title", bounds=(528, 291, 1020, 356)),
    ]


def _yt_filter_sheet_frame(dropdown: str, *, selected: bool = False) -> list[Element]:
    return [
        _el(text="Search filters", rid="com.google.android.youtube:id/title", bounds=(108, 402, 606, 483)),
        _el(text="Type", rid="com.google.android.youtube:id/label", bounds=(180, 580, 396, 637)),
        _el(
            text=dropdown,
            rid="com.google.android.youtube:id/spinner_dropdown_item",
            bounds=(420, 537, 888, 681),
            clickable=False,
            selected=selected,
        ),
        _el(text="Duration", rid="com.google.android.youtube:id/label", bounds=(180, 724, 396, 781)),
        _el(text="Any", rid="com.google.android.youtube:id/spinner_dropdown_item", bounds=(420, 681, 888, 825), clickable=False),
        _el(text="Cancel", rid="com.google.android.youtube:id/cancel", bounds=(495, 1974, 720, 2094)),
        _el(text="Apply", rid="com.google.android.youtube:id/apply", bounds=(744, 1974, 948, 2094)),
    ]


def _yt_filter_results_frame() -> list[Element]:
    return [
        _el(desc="Navigate up", bounds=(0, 108, 168, 252)),
        _el(text="hololive", rid="com.google.android.youtube:id/search_query", bounds=(168, 132, 672, 228)),
        _el(desc="Clear", rid="com.google.android.youtube:id/search_clear", bounds=(672, 108, 816, 252)),
        _el(desc="More options", bounds=(960, 108, 1080, 252)),
        _el(desc="Hololive First Collab Moment - 54 seconds - Go to channel - play video", bounds=(0, 252, 1080, 1075)),
        _el(desc="Home", bounds=(0, 2196, 270, 2340), selected=True),
        _el(desc="Shorts", bounds=(270, 2196, 540, 2340), selected=False),
        _el(desc="You", bounds=(810, 2196, 1080, 2340), selected=False),
    ]


def _yt_shorts_player_frame(creator: str, caption: str) -> list[Element]:
    return [
        _el(rid="com.google.android.youtube:id/reel_watch_player", bounds=(0, 0, 1080, 2196), clickable=False),
        _el(rid="com.google.android.youtube:id/reel_player_overlay_root", bounds=(0, 0, 1080, 2196), clickable=False),
        _el(rid="com.google.android.youtube:id/reel_time_bar", bounds=(0, 2120, 1080, 2196), clickable=False),
        _el(desc="Pause video", rid="com.google.android.youtube:id/reel_play_pause_button", bounds=(440, 1050, 640, 1250)),
        _el(text=creator, bounds=(48, 1780, 600, 1840)),
        _el(text=caption, bounds=(48, 1860, 780, 1960), clickable=False),
        _el(desc="like this video along with 5 thousand other people", bounds=(888, 1104, 1080, 1284)),
        _el(desc="Remix", bounds=(888, 1824, 1080, 2004)),
        _el(desc="Home", bounds=(0, 2196, 270, 2340), selected=False),
        _el(desc="Shorts", bounds=(270, 2196, 540, 2340), selected=True),
        _el(desc="Create", bounds=(540, 2196, 810, 2340), selected=False),
        _el(desc="You", bounds=(810, 2196, 1080, 2340), selected=False),
    ]


def _yt_creator_shorts_frame() -> list[Element]:
    return [
        _el(desc="Navigate up", bounds=(0, 108, 168, 252)),
        _el(text="hololive English", bounds=(180, 139, 598, 220), clickable=False),
        _el(desc="Subscribe to hololive English.", rid="com.google.android.youtube:id/subscribe_button", bounds=(48, 1013, 1032, 1133)),
        _el(desc="Home", rid="com.google.android.youtube:id/tabs_bar_text_tab_view", bounds=(48, 1157, 192, 1301), selected=False),
        _el(desc="Videos", rid="com.google.android.youtube:id/tabs_bar_text_tab_view", bounds=(192, 1157, 412, 1301), selected=False),
        _el(desc="Shorts", rid="com.google.android.youtube:id/tabs_bar_text_tab_view", bounds=(412, 1157, 628, 1301), selected=True),
        _el(text="Shorts", rid="com.google.android.youtube:id/text", bounds=(484, 1197, 628, 1262), clickable=False, selected=True),
        _el(desc="The Smartest Milkmaids 2.0 #hololive #vtuber, 61 thousand views - play Short", bounds=(0, 1469, 358, 2066)),
        _el(desc="Home", bounds=(0, 2196, 270, 2340), selected=True),
        _el(desc="Shorts", bounds=(270, 2196, 540, 2340), selected=False),
        _el(desc="You", bounds=(810, 2196, 1080, 2340), selected=False),
    ]


def _yt_creator_videos_frame() -> list[Element]:
    return [
        _el(desc="Navigate up", bounds=(0, 108, 168, 252)),
        _el(desc="Ahoy VTuber Ch.", bounds=(177, 534, 904, 648), clickable=False),
        _el(desc="Subscribe to Ahoy VTuber Ch..", rid="com.google.android.youtube:id/subscribe_button", bounds=(48, 756, 1032, 876)),
        _el(desc="Videos", rid="com.google.android.youtube:id/tabs_bar_text_tab_view", bounds=(48, 900, 196, 1044), selected=True),
        _el(desc="Posts", rid="com.google.android.youtube:id/tabs_bar_text_tab_view", bounds=(196, 900, 412, 1044), selected=False),
        _el(desc="Hololive First Collab Moment - 1 minute, 24 seconds - Go to channel - Sample VTuber Ch. - play video", bounds=(0, 1212, 1080, 1525)),
        _el(desc="Home", bounds=(0, 2196, 270, 2340), selected=True),
        _el(desc="Shorts", bounds=(270, 2196, 540, 2340), selected=False),
        _el(desc="You", bounds=(810, 2196, 1080, 2340), selected=False),
    ]


def _search_fixture(tmp_path: Path) -> nr.CapturedSessionIndex:
    home = [
        _el(desc="Home", rid="com.instagram.android:id/feed_tab", bounds=(0, 2300, 200, 2440), selected=True),
        _el(desc="Search and explore", rid="com.instagram.android:id/search_tab", bounds=(200, 2300, 400, 2440)),
    ]
    search_input = [
        _el(text="Search", rid="com.instagram.android:id/action_bar_search_edit_text", bounds=(50, 100, 950, 200)),
    ]
    results = [
        _el(text="hololive", rid="com.instagram.android:id/action_bar_search_edit_text", bounds=(168, 129, 1020, 261)),
        _el(text="For you", bounds=(84, 299, 212, 347), clickable=False, selected=True),
        _el(text="Accounts", bounds=(308, 299, 472, 347), clickable=False, selected=False),
    ]
    events = [{"t": "search", "query": "hololive", "ok": True}]
    return _capture(tmp_path, "20261215-160000-000010-instagram-search_guard", [home, search_input, results], events)


def test_submit_requires_search_state(tmp_path: Path) -> None:
    session = _search_fixture(tmp_path)
    clock = SimClock()
    screen = nr.CaptureSessionScreen(session, clock)
    phone = nr.CaptureSessionPhone(session.app, clock)
    phone.screen_ref = screen
    _tap_named(screen, "Search and explore")
    assert screen.state == "search_input"
    screen.type_text("hololive")
    screen.press_back()
    assert screen.state == "home"
    missing_before = len(screen.missing_transitions)
    phone.shell("input keyevent 66")
    assert screen.state == "home", "keyevent 66 outside search_input must not open results_top"
    assert screen.submitted_queries == []
    assert len(screen.missing_transitions) > missing_before, "failed submit needs a missing transition"
    assert not any(t.get("to") == "results_top" and t.get("ok") for t in screen.transitions)


def test_submit_requires_recorded_query_match(tmp_path: Path) -> None:
    session = _search_fixture(tmp_path)
    clock = SimClock()
    screen = nr.CaptureSessionScreen(session, clock)
    phone = nr.CaptureSessionPhone(session.app, clock)
    phone.screen_ref = screen
    _tap_named(screen, "Search and explore")
    screen.type_text("kobo kanaeru")
    missing_before = len(screen.missing_transitions)
    phone.shell("input keyevent 66")
    assert screen.state == "search_input", "unrecorded query must not open results_top"
    assert screen.submitted_queries == []
    assert len(screen.missing_transitions) > missing_before, "query mismatch needs a missing transition"


@pytest.mark.parametrize(
    "builder",
    [_ig_profile_fixture, _tt_profile_fixture, _yt_profile_fixture],
    ids=["instagram", "tiktok", "youtube"],
)
def test_wrong_result_row_never_opens_captured_active_profile(tmp_path: Path, builder) -> None:
    session, matching_label, wrong_label = builder(tmp_path)
    clock = SimClock()
    screen = nr.CaptureSessionScreen(session, clock)
    initial_state = screen.state
    assert initial_state in {"results_accounts", "results_users", "results_top"}

    wrong = next(e for e in screen.elements() if wrong_label in (e.text, e.desc))
    missing_before = len(screen.missing_transitions)
    screen.tap(wrong)
    assert screen.state == initial_state, f"wrong row {wrong_label!r} must not open the captured active profile"
    assert len(screen.missing_transitions) > missing_before, "wrong row tap needs a missing transition"

    # Positive control on a fresh screen: the row matching the captured active profile still opens it.
    ok_screen = nr.CaptureSessionScreen(session, clock)
    matching = next(e for e in ok_screen.elements() if matching_label in (e.text, e.desc))
    ok_screen.tap(matching)
    assert ok_screen.state == "creator_profile"


def _yt_filter_fixture(tmp_path: Path, label: str, *, selected: bool) -> nr.CapturedSessionIndex:
    events = [{"t": "search", "query": "hololive", "ok": True}]
    return _capture(
        tmp_path,
        f"20261215-160000-000020-youtube-filter_unselected_{label.casefold()}_{int(selected)}",
        [
            _yt_results_frame(),
            _yt_filter_menu_frame(),
            _yt_filter_sheet_frame(label, selected=selected),
            _yt_filter_results_frame(),
        ],
        events,
    )


def _yt_selected_filter_session(tmp_path: Path) -> nr.CapturedSessionIndex:
    events = [{"t": "search", "query": "hololive", "ok": True}]
    picker = [
        _el(text="All", rid="com.google.android.youtube:id/spinner_dropdown_item", bounds=(420, 537, 888, 681)),
        _el(text="Videos", rid="com.google.android.youtube:id/spinner_dropdown_item", bounds=(420, 681, 888, 825)),
        _el(text="Shorts", rid="com.google.android.youtube:id/spinner_dropdown_item", bounds=(420, 825, 888, 969)),
        _el(text="Channels", rid="com.google.android.youtube:id/spinner_dropdown_item", bounds=(420, 969, 888, 1113)),
        _el(text="Playlists", rid="com.google.android.youtube:id/spinner_dropdown_item", bounds=(420, 1113, 888, 1257)),
        _el(text="Movies", rid="com.google.android.youtube:id/spinner_dropdown_item", bounds=(420, 1257, 888, 1401)),
    ]
    return _capture(
        tmp_path,
        "20261215-160000-000021-youtube-filter_selected_shorts",
        [
            _yt_results_frame(),
            _yt_filter_menu_frame(),
            _yt_filter_sheet_frame("All", selected=False),
            picker,
            _yt_filter_sheet_frame("Shorts", selected=True),
            _yt_filter_results_frame(),
        ],
        events,
    )


def test_youtube_unselected_filter_sheet_stays_unselected(tmp_path: Path) -> None:
    # Option text alone ("Shorts" or "Channels") with selected=False must not claim the
    # sheet is selected.
    for label in ("Shorts", "Channels"):
        session = _yt_filter_fixture(tmp_path / label.casefold(), label, selected=False)
        sheet_frame = next(f for f in session.all_frames if f.name == "screen-0003")
        in_unselected = any(f.name == sheet_frame.name for f in session.surfaces.get("yt_filter_sheet", []))
        in_selected = any(f.name == sheet_frame.name for f in session.surfaces.get("yt_filter_sheet_selected", []))
        assert in_unselected, f"{label!r} with selected=False must stay yt_filter_sheet"
        assert not in_selected, f"{label!r} with selected=False must not be yt_filter_sheet_selected"


def test_youtube_filter_apply_blocked_without_selected_state(tmp_path: Path) -> None:
    session = _yt_filter_fixture(tmp_path, "Channels", selected=False)
    screen = nr.CaptureSessionScreen(session, SimClock())
    assert screen.state == "results_top"
    _tap_named(screen, "More options")
    _tap_named(screen, "Search filters")
    assert screen.state == "yt_filter_sheet"
    _tap_named(screen, "Apply")
    assert screen.state == "yt_filter_sheet", "Apply on an unselected filter sheet must not open filtered results"
    assert not any(t.get("to") == "results_filtered" and t.get("ok") for t in screen.transitions)
    assert screen.missing_transitions, "Apply without a selected filter option needs a missing transition"


def test_youtube_creator_shorts_tab_not_classified_as_feed(tmp_path: Path) -> None:
    events = [{"t": "search", "query": "hololive", "ok": True}]
    session = _capture(
        tmp_path,
        "20261215-160000-000030-youtube-creator_shorts_misclassification",
        [
            _yt_results_frame(),
            _yt_creator_shorts_frame(),
            _yt_creator_videos_frame(),
        ],
        events,
    )
    creator_shorts = next(f for f in session.all_frames if f.name == "screen-0002")
    creator_videos = next(f for f in session.all_frames if f.name == "screen-0003")

    assert creator_shorts.name not in {f.name for f in session.feed_sample}, (
        "selected Shorts tab on a creator channel must not be organic feed sample"
    )
    assert any(f.name == creator_shorts.name for f in session.surfaces.get("creator_shorts", [])), (
        "selected Shorts tab on a creator channel must classify as creator_shorts"
    )
    # Positive control: the creator Videos tab still classifies as creator_videos.
    assert any(f.name == creator_videos.name for f in session.surfaces.get("creator_videos", []))


def test_youtube_real_shorts_player_not_classified_as_feed(tmp_path: Path) -> None:
    events = [{"t": "search", "query": "hololive", "ok": True}]
    session = _capture(
        tmp_path,
        "20261215-160000-000031-youtube-real_shorts_player_misclassification",
        [
            _yt_results_frame(),
            _yt_shorts_player_frame("@hololiveEnglish", "Hololive EN collab clip #hololive #vtuber"),
        ],
        events,
    )
    shorts_player = next(f for f in session.all_frames if f.name == "screen-0002")
    assert nr.is_real_video_player("youtube", shorts_player.elements, long_form=False) is True
    assert shorts_player.name not in {f.name for f in session.feed_sample}, (
        "a real Shorts player must not be stored as organic feed sample"
    )
    assert any(f.name == shorts_player.name for f in session.seed_playback), (
        "a real Shorts player must classify as seed_playback, not organic feed"
    )


def _yt_feed_nav_session(tmp_path: Path, *, with_feed_sample: bool) -> nr.CapturedSessionIndex:
    def frame(name: str, index: int, creator: str, caption: str) -> nr.FrameEntry:
        return nr.FrameEntry(name=name, index=index, elements=_yt_shorts_player_frame(creator, caption))

    seed_frames = [
        frame("screen-0001", 1, "@hololiveEnglish", "Hololive EN collab clip #hololive #vtuber"),
        frame("screen-0002", 2, "@hololiveIndonesia", "Hololive ID karaoke moment #hololive #vtuber"),
    ]
    feed_frames = [
        frame("screen-0003", 3, "@unrelatedcreator", "organic feed clip one #fyp"),
        frame("screen-0004", 4, "@unrelatedcreator", "organic feed clip two #fyp"),
    ]
    return nr.CapturedSessionIndex(
        folder=tmp_path,
        source="unit",
        app="youtube",
        label="feed_nav_ok" if with_feed_sample else "feed_nav",
        case_name="unit_youtube_feed_nav_ok" if with_feed_sample else "unit_youtube_feed_nav",
        surfaces={"seed_playback": seed_frames},
        seed_playback=seed_frames,
        feed_sample=feed_frames if with_feed_sample else [],
        all_frames=list(seed_frames),
        screen_size=(1080, 2460),
    )


def test_failed_feed_tab_navigation_plus_swipe_never_samples_seed_playback(tmp_path: Path) -> None:
    session = _yt_feed_nav_session(tmp_path, with_feed_sample=False)
    screen = nr.CaptureSessionScreen(session, SimClock())
    assert screen.state == "seed_playback"
    screen.seed_playback_idx = 0
    screen.in_feed_phase = True
    feed_tab = next(e for e in screen.elements() if e.says("Shorts") and e.center[1] > 2460 * 0.84)
    screen.tap(feed_tab)
    assert screen.state == "seed_playback"
    assert any("seed_playback->feed_sample" in m for m in screen.missing_transitions)

    screen.swipe_up()
    assert screen.state == "seed_playback"
    assert screen.seed_playback_idx == 0, "swipe after failed feed-tab navigation must not advance seed playback"
    screen.elements()
    assert screen.last_frame_name == "screen-0001", "failed feed navigation must not surface the next seed video as feed"
    assert not any(
        str(t.get("reason", "")).startswith("next_video")
        for t in screen.transitions
        if t.get("from") == "seed_playback" and t.get("ok")
    )


def _assert_valid_search_positive(tmp_path: Path) -> None:
    session = _search_fixture(tmp_path)
    clock = SimClock()
    screen = nr.CaptureSessionScreen(session, clock)
    phone = nr.CaptureSessionPhone(session.app, clock)
    phone.screen_ref = screen
    _tap_named(screen, "Search and explore")
    screen.type_text("hololive")
    phone.shell("input keyevent 66")
    assert screen.state == "results_top"
    assert screen.submitted_queries == ["hololive"]


def test_positive_controls_remain_green(tmp_path: Path) -> None:
    _assert_valid_search_positive(tmp_path / "search")
    for idx, builder in enumerate((_ig_profile_fixture, _tt_profile_fixture, _yt_profile_fixture)):
        session, matching_label, _wrong_label = builder(tmp_path / f"profile_{idx}")
        screen = nr.CaptureSessionScreen(session, SimClock())
        matching = next(e for e in screen.elements() if matching_label in (e.text, e.desc))
        screen.tap(matching)
        assert screen.state == "creator_profile"

    # Positive filter control: a truly selected Shorts sheet still applies and opens filtered results.
    selected_session = _yt_selected_filter_session(tmp_path / "filter_selected")
    ok_screen = nr.CaptureSessionScreen(selected_session, SimClock())
    assert ok_screen.state == "results_top"
    _tap_named(ok_screen, "More options")
    _tap_named(ok_screen, "Search filters")
    _tap_named(ok_screen, "All")
    assert ok_screen.state == "yt_filter_type_picker"
    _tap_named(ok_screen, "Shorts")
    assert ok_screen.state == "yt_filter_sheet_selected"
    _tap_named(ok_screen, "Apply")
    assert ok_screen.state == "results_filtered"

    # Positive YT classification control: creator Videos tab and real-player recognition stay intact.
    events = [{"t": "search", "query": "hololive", "ok": True}]
    videos_session = _capture(
        tmp_path / "yt_videos",
        "20261215-160000-000040-youtube-videos_control",
        [_yt_results_frame(), _yt_creator_videos_frame()],
        events,
    )
    videos_frame = next(f for f in videos_session.all_frames if f.name == "screen-0002")
    assert any(f.name == videos_frame.name for f in videos_session.surfaces.get("creator_videos", []))
    assert nr.is_real_video_player(
        "youtube",
        _yt_shorts_player_frame("@hololiveEnglish", "Hololive EN collab clip #hololive #vtuber"),
        long_form=False,
    ) is True

    # Positive feed control: with feed_sample captured, feed tab tap enters feed and swipe advances feed only.
    ok_session = _yt_feed_nav_session(tmp_path / "feed_ok", with_feed_sample=True)
    ok_feed_screen = nr.CaptureSessionScreen(ok_session, SimClock())
    ok_feed_screen.seed_playback_idx = 0
    ok_feed_screen.in_feed_phase = True
    ok_feed_tab = next(e for e in ok_feed_screen.elements() if e.says("Shorts") and e.center[1] > 2460 * 0.84)
    ok_feed_screen.tap(ok_feed_tab)
    assert ok_feed_screen.state == "feed_sample"
    ok_feed_screen.swipe_up()
    assert ok_feed_screen.state == "feed_sample"
    assert ok_feed_screen.feed_idx == 1
    assert ok_feed_screen.seed_playback_idx == 0

"""Control tests for NSF2 capture replay: edge cases the base transition tests do not cover.

Each negative control has a positive twin that proves the guard blocks only the wrong action.
Fixtures reuse the label, resource id and bounds shapes of the 2026-12-15 vtubers captures.
No phone, adb, network or production code is touched.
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

IG = "com.instagram.android:id/"
TT = "com.zhiliaoapp.musically:id/"
YT = "com.google.android.youtube:id/"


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
        text=text, desc=desc, resource_id=rid, bounds=bounds,
        clickable=clickable, enabled=True, selected=selected,
    )


def _dump(path: Path, elements: list[Element]) -> None:
    rows = [
        {
            "text": e.text, "desc": e.desc, "resource_id": e.resource_id, "bounds": list(e.bounds),
            "enabled": e.enabled, "clickable": e.clickable, "selected": e.selected, "checked": e.checked,
        }
        for e in elements
    ]
    path.write_text(json.dumps(rows), encoding="utf-8")


def _capture(tmp_path: Path, app: str, frames: list[list[Element]], events: list[dict]) -> nr.CapturedSessionIndex:
    cap = tmp_path / f"20261215-170000-000001-{app}-control"
    cap.mkdir(parents=True)
    (cap / "events.json").write_text(json.dumps(events), encoding="utf-8")
    for number, elements in enumerate(frames, 1):
        _dump(cap / f"screen-{number:04d}.json", elements)
    return nr.index_probe_capture(cap, "unit")


def _screen(session: nr.CapturedSessionIndex) -> nr.CaptureSessionScreen:
    return nr.CaptureSessionScreen(session, SimClock())


def _find(screen: nr.CaptureSessionScreen, label: str, *, nth: int = 0) -> Element:
    hits = [e for e in screen.elements() if label in (e.text, e.desc)]
    return hits[nth]


def _transitioned_to(screen: nr.CaptureSessionScreen, state: str) -> bool:
    return any(t.get("to") == state and t.get("ok") for t in screen.transitions)


# ---------------------------------------------------------------------------
# Instagram: search input, result rows, creator binding
# ---------------------------------------------------------------------------

def _ig_home() -> list[Element]:
    return [
        _el(desc="Home", rid=IG + "feed_tab", bounds=(0, 2300, 200, 2440), selected=True),
        _el(desc="Search and explore", rid=IG + "search_tab", bounds=(200, 2300, 400, 2440)),
    ]


def _ig_input_with_suggestions() -> list[Element]:
    return [
        _el(text="Search", rid=IG + "action_bar_search_edit_text", bounds=(168, 129, 936, 261)),
        _el(text="kobo kanaeru", desc="kobo kanaeru", rid=IG + "row_search_keyword_title", bounds=(240, 316, 508, 370), clickable=False),
        _el(text="moona hoshinova", desc="moona hoshinova", rid=IG + "row_search_keyword_title", bounds=(240, 516, 739, 570), clickable=False),
    ]


def _ig_results(query: str = "Kobo Kanaeru", *, tab: str = "Accounts") -> list[Element]:
    return [
        _el(text=query, rid=IG + "action_bar_search_edit_text", bounds=(168, 129, 1020, 261)),
        _el(text="For you", bounds=(84, 299, 212, 347), clickable=False, selected=(tab == "For you")),
        _el(text="Accounts", bounds=(308, 299, 472, 347), clickable=False, selected=(tab == "Accounts")),
        _el(rid=IG + "row_search_user_container", bounds=(3, 399, 1079, 573)),
        _el(text="kobokanaeru", rid=IG + "row_search_user_username", bounds=(243, 433, 495, 486), clickable=False),
        _el(text="Kobo Kanaeru", rid=IG + "row_search_user_fullname", bounds=(243, 486, 481, 532), clickable=False),
        _el(text="Follow", desc="Follow kobokanaeru", rid=IG + "row_search_user_follow_button", bounds=(743, 438, 1031, 534)),
        _el(rid=IG + "row_search_user_container", bounds=(3, 576, 1079, 750)),
        _el(text="kobokanaeru._", rid=IG + "row_search_user_username", bounds=(243, 613, 531, 666), clickable=False),
        _el(text="Kobo Kanaeru", rid=IG + "row_search_user_fullname", bounds=(243, 666, 481, 712), clickable=False),
        _el(rid=IG + "row_search_user_container", bounds=(3, 750, 1079, 924)),
        _el(text="moonahoshinova", rid=IG + "row_search_user_username", bounds=(243, 787, 600, 840), clickable=False),
        _el(text="Moona Hoshinova", rid=IG + "row_search_user_fullname", bounds=(243, 840, 520, 886), clickable=False),
    ]


def _ig_profile(handle: str, full_name: str) -> list[Element]:
    return [
        _el(text=handle, rid=IG + "action_bar_title", bounds=(192, 108, 600, 276), clickable=False),
        _el(text=full_name, rid=IG + "profile_header_full_name_above_vanity", bounds=(390, 300, 1032, 419), clickable=False),
        _el(desc="Grid view", rid=IG + "profile_tab_icon_view", bounds=(0, 1421, 270, 1565), selected=True),
        _el(desc="Reel by tile at row 1, column 1", rid=IG + "image_button", bounds=(0, 1566, 358, 2041)),
    ]


def _ig_player(author: str, caption: str) -> list[Element]:
    return [
        _el(rid=IG + "clips_viewer_container", bounds=(0, 0, 1080, 2340), clickable=False),
        _el(text=author, rid=IG + "clips_author_username", bounds=(48, 1900, 500, 1960)),
        _el(text=caption, rid=IG + "clips_caption_text", bounds=(48, 1980, 900, 2100), clickable=False),
        _el(desc="Like", rid=IG + "like_button", bounds=(900, 1100, 1080, 1280)),
        _el(desc="Pause", bounds=(440, 1050, 640, 1250)),
    ]


def _ig_session(tmp_path: Path, frames: list[list[Element]], events: list[dict] | None = None) -> nr.CapturedSessionIndex:
    return _capture(tmp_path, "instagram", frames, events if events is not None else [{"t": "search", "query": "Kobo Kanaeru", "ok": True}])


def test_suggestion_row_submits_its_own_recorded_text_not_a_stale_typed_query(tmp_path: Path) -> None:
    session = _ig_session(tmp_path, [_ig_home(), _ig_input_with_suggestions(), _ig_results(tab="For you")])
    # Negative: the row text is not a recorded query, even though the typed text is.
    stale = _screen(session)
    stale.tap(_find(stale, "Search and explore"))
    stale.type_text("Kobo Kanaeru")
    stale.tap(_find(stale, "moona hoshinova"))
    assert stale.state == "search_input"
    assert stale.submitted_queries == []
    assert any("submit_unrecorded_query" in m for m in stale.missing_transitions)
    # Positive twin: the recorded row text opens the captured results, case ignored.
    ok = _screen(session)
    ok.tap(_find(ok, "Search and explore"))
    ok.tap(_find(ok, "kobo kanaeru"))
    assert ok.state == "results_top"
    assert ok.submitted_queries == ["kobo kanaeru"]


def test_recorded_events_win_over_a_query_shown_in_a_result_frame(tmp_path: Path) -> None:
    # The results frame shows "Kobo Kanaeru" but the events recorded only "hololive".
    session = _ig_session(
        tmp_path, [_ig_home(), _ig_input_with_suggestions(), _ig_results(tab="For you")],
        events=[{"t": "search", "query": "hololive", "ok": True}],
    )
    screen = _screen(session)
    screen.tap(_find(screen, "Search and explore"))
    screen.type_text("Kobo Kanaeru")
    screen.on_submit()
    assert screen.state == "search_input"
    assert screen.submitted_queries == []
    screen.type_text("  Hololive  ")
    screen.on_submit()
    assert screen.state == "results_top"
    assert screen.submitted_queries == ["Hololive"]


def test_spaceless_handle_query_matches_recorded_name_but_rejects_lookalikes(tmp_path: Path) -> None:
    session = _ig_session(tmp_path, [_ig_home(), _ig_input_with_suggestions(), _ig_results(tab="For you")])
    bad = _screen(session)
    bad.tap(_find(bad, "Search and explore"))
    bad.type_text("kobo.naeru")
    bad.on_submit()
    assert bad.state == "search_input"
    assert bad.submitted_queries == []
    ok = _screen(session)
    ok.tap(_find(ok, "Search and explore"))
    ok.type_text("kobokanaeru")
    ok.on_submit()
    assert ok.state == "results_top"
    assert ok.submitted_queries == ["kobokanaeru"]


def test_unreadable_query_without_events_is_not_invented(tmp_path: Path) -> None:
    placeholder_results = _ig_results(query="Search", tab="For you")
    session = _ig_session(tmp_path, [_ig_home(), _ig_input_with_suggestions(), placeholder_results], events=[])
    screen = _screen(session)
    screen.tap(_find(screen, "Search and explore"))
    screen.type_text("anything")
    screen.on_submit()
    assert screen.state == "search_input"
    assert screen.submitted_queries == []


@pytest.mark.parametrize(
    ("label", "nth"),
    [("kobokanaeru._", 0), ("moonahoshinova", 0)],
    ids=["lookalike_username", "other_account_username"],
)
def test_ig_wrong_username_never_opens_the_exact_target_profile(tmp_path: Path, label: str, nth: int) -> None:
    session = _ig_session(tmp_path, [_ig_results(), _ig_profile("kobokanaeru", "Kobo Kanaeru (x)")])
    wrong = _screen(session)
    wrong.tap(_find(wrong, label, nth=nth))
    assert wrong.state == "results_accounts"
    assert not _transitioned_to(wrong, "creator_profile")
    assert any("row_not_captured" in m for m in wrong.missing_transitions)
    ok = _screen(session)
    ok.tap(_find(ok, "kobokanaeru"))
    assert ok.state == "creator_profile"


def test_ig_row_container_and_fullname_resolve_to_their_own_row_only(tmp_path: Path) -> None:
    session = _ig_session(tmp_path, [_ig_results(), _ig_profile("kobokanaeru", "Kobo Kanaeru (x)")])
    containers = [e for e in _screen(session).elements() if e.resource_id.endswith("row_search_user_container")]
    fullnames = [e for e in _screen(session).elements() if e.resource_id.endswith("row_search_user_fullname")]
    # Negative: the second row container (kobokanaeru._) and its fullname never open the target.
    for wrong in (containers[1], fullnames[1]):
        screen = _screen(session)
        screen.tap(wrong)
        assert screen.state == "results_accounts", wrong
    # Positive: the first row container and its fullname open it.
    for right in (containers[0], fullnames[0]):
        screen = _screen(session)
        screen.tap(right)
        assert screen.state == "creator_profile", right


def test_ig_row_spanning_several_usernames_is_ambiguous_and_blocked(tmp_path: Path) -> None:
    results = _ig_results()
    results.append(_el(rid=IG + "row_search_user_info_container", bounds=(0, 380, 1080, 930)))
    session = _ig_session(tmp_path, [results, _ig_profile("kobokanaeru", "Kobo Kanaeru (x)")])
    screen = _screen(session)
    big = next(e for e in screen.elements() if e.resource_id.endswith("row_search_user_info_container"))
    screen.tap(big)
    assert screen.state == "results_accounts"
    assert any("ambiguous" in m for m in screen.missing_transitions)


def test_ig_second_creator_row_opens_its_own_profile_frame_not_the_first(tmp_path: Path) -> None:
    session = _ig_session(
        tmp_path,
        [
            _ig_results(),
            _ig_profile("kobokanaeru", "Kobo Kanaeru (x)"),
            _ig_profile("moonahoshinova", "Moona Hoshinova"),
        ],
    )
    screen = _screen(session)
    screen.tap(_find(screen, "moonahoshinova"))
    assert screen.state == "creator_profile"
    titles = [e.text for e in screen.elements() if e.resource_id.endswith("action_bar_title")]
    assert titles == ["moonahoshinova"]


def test_ig_tile_opens_only_the_creators_own_seed_playback(tmp_path: Path) -> None:
    session = _ig_session(
        tmp_path,
        [
            _ig_results(),
            _ig_profile("kobokanaeru", "Kobo Kanaeru (x)"),
            _ig_player("braceyourselfgames", "we are so excited to have hakos baelz"),
            _ig_player("kobokanaeru", "natori propose cover"),
        ],
    )
    assert len(session.seed_playback) == 2
    screen = _screen(session)
    screen.tap(_find(screen, "kobokanaeru"))
    tile = next(e for e in screen.elements() if e.desc.startswith("Reel by"))
    screen.tap(tile)
    assert screen.state == "seed_playback"
    players = [e.text for e in screen.elements() if e.resource_id.endswith("clips_author_username")]
    assert players == ["kobokanaeru"], "the other creator's reel must be skipped"
    # A further swipe has no more reels of this creator: no wrap to the other creator.
    screen.swipe_up()
    assert [e.text for e in screen.elements() if e.resource_id.endswith("clips_author_username")] == ["kobokanaeru"]
    assert "seed_playback:end_of_captured_videos" in screen.missing_transitions


def test_ig_generic_clickable_at_some_y_is_not_a_reel_tile(tmp_path: Path) -> None:
    profile = _ig_profile("kobokanaeru", "Kobo Kanaeru (x)")
    profile.append(_el(desc="Message", bounds=(340, 1100, 626, 1200)))
    session = _ig_session(tmp_path, [_ig_results(), profile, _ig_player("kobokanaeru", "natori propose cover")])
    screen = _screen(session)
    screen.tap(_find(screen, "kobokanaeru"))
    screen.tap(_find(screen, "Message"))
    assert screen.state == "creator_profile"
    assert not _transitioned_to(screen, "seed_playback")


# ---------------------------------------------------------------------------
# TikTok: rows with bidi marks and display names
# ---------------------------------------------------------------------------

def _tt_results() -> list[Element]:
    return [
        _el(text="hololive", rid=TT + "i3_", bounds=(138, 126, 936, 246)),
        _el(text="Top", bounds=(288, 264, 444, 384)),
        _el(text="Users", bounds=(444, 264, 625, 384), clickable=False, selected=True),
        _el(rid=TT + "vku", bounds=(0, 408, 1080, 630), clickable=True),
        _el(text="\u200e\u2068suisei_hosimati_hololive\u2069", rid=TT + "tv_username", bounds=(258, 442, 732, 499), clickable=False),
        _el(text="Suisei display", rid=TT + "tv_aweme_id", bounds=(258, 499, 732, 547), clickable=False),
        _el(text="454.8K followers", rid=TT + "tv_desc", bounds=(258, 547, 732, 595), clickable=False),
        _el(text="Follow", rid=TT + "ufr", bounds=(768, 468, 1032, 564)),
        _el(rid=TT + "vku", bounds=(0, 630, 1080, 852), clickable=True),
        _el(text="\u200e\u2068hololive_official\u2069", rid=TT + "tv_username", bounds=(258, 664, 591, 721), clickable=False),
        _el(text="hololive production", rid=TT + "tv_aweme_id", bounds=(258, 721, 732, 769), clickable=False),
        _el(text="780.5K followers", rid=TT + "tv_desc", bounds=(258, 769, 732, 817), clickable=False),
    ]


def _tt_profile(handle: str, display: str) -> list[Element]:
    return [
        _el(text=display, bounds=(36, 292, 688, 376), clickable=False),
        _el(text=f"@{handle}\ufffc", rid=TT + "ta5", bounds=(36, 382, 382, 427), clickable=False),
        _el(desc="Videos", bounds=(294, 1029, 540, 1149), selected=True),
        _el(desc="Video 1, 50K views", rid=TT + "f_g", bounds=(0, 1200, 360, 1700)),
        _el(desc="More options", bounds=(954, 132, 1056, 240), clickable=True),
    ]


def _tt_player(author: str, caption: str) -> list[Element]:
    return [
        _el(desc="Video", rid=TT + "long_press_layout", bounds=(0, 0, 1080, 2340), clickable=False),
        _el(text=author, rid=TT + "title", bounds=(36, 1900, 500, 1960)),
        _el(text=caption, rid=TT + "desc", bounds=(36, 1980, 900, 2100), clickable=False),
        _el(desc="Like video. 5K likes", bounds=(900, 1100, 1080, 1280)),
        _el(desc="Pause", bounds=(440, 1050, 640, 1250)),
    ]


def _tt_session(tmp_path: Path, frames: list[list[Element]]) -> nr.CapturedSessionIndex:
    return _capture(tmp_path, "tiktok", frames, [{"t": "search", "query": "hololive", "ok": True}])


@pytest.mark.parametrize("rid", ["tv_username", "tv_aweme_id", "tv_desc", "vku"])
def test_tt_row_parts_resolve_to_their_own_username_with_bidi_marks(tmp_path: Path, rid: str) -> None:
    session = _tt_session(tmp_path, [_tt_results(), _tt_profile("hololive_official", "hololive production")])
    elements = _screen(session).elements()
    rows = [e for e in elements if e.resource_id.endswith(rid)]
    assert len(rows) == 2
    wrong = _screen(session)
    wrong.tap(rows[0])
    assert wrong.state == "results_users", f"{rid} of the other row must not open the target"
    assert not _transitioned_to(wrong, "creator_profile")
    ok = _screen(session)
    ok.tap(rows[1])
    assert ok.state == "creator_profile"


def test_tt_tap_xy_on_username_routes_through_row_container_only_for_captured_creator(tmp_path: Path) -> None:
    session = _tt_session(tmp_path, [_tt_results(), _tt_profile("hololive_official", "hololive production")])
    wrong = _screen(session)
    wrong_user = next(e for e in wrong.elements() if "suisei_hosimati_hololive" in e.text)
    wrong.tap_xy(*wrong_user.center)
    assert wrong.state == "results_users"
    assert not _transitioned_to(wrong, "creator_profile")
    ok = _screen(session)
    right_user = next(e for e in ok.elements() if "hololive_official" in e.text)
    ok.tap_xy(*right_user.center)
    assert ok.state == "creator_profile"


def test_tt_retry_and_unknown_taps_do_not_open_a_profile(tmp_path: Path) -> None:
    results = _tt_results() + [_el(text="Retry", bounds=(400, 1500, 700, 1600))]
    session = _tt_session(tmp_path, [results, _tt_profile("hololive_official", "hololive production")])
    screen = _screen(session)
    screen.tap(_find(screen, "Retry"))
    assert screen.state == "results_users"
    assert not _transitioned_to(screen, "creator_profile")
    assert any("tap_retry_not_captured" in m for m in screen.missing_transitions)


def test_tt_tile_requires_a_real_tile_and_the_creators_own_playback(tmp_path: Path) -> None:
    session = _tt_session(
        tmp_path,
        [
            _tt_results(),
            _tt_profile("hololive_official", "hololive production"),
            _tt_player("someone else", "unrelated video one"),
            _tt_player("hololive production", "hololive records music stage"),
        ],
    )
    assert len(session.seed_playback) == 2
    # Negative: a non-tile control at a low y does not start playback.
    no_tile = _screen(session)
    no_tile.tap(_find(no_tile, "hololive_official\u2069".join(["\u200e\u2068", ""]) if False else "\u200e\u2068hololive_official\u2069"))
    assert no_tile.state == "creator_profile"
    no_tile.elements()
    no_tile.tap(_find(no_tile, "More options"))
    assert no_tile.state == "creator_profile"
    # Positive: the real tile opens the creator's own video, skipping the unrelated one.
    ok = _screen(session)
    ok.tap(_find(ok, "\u200e\u2068hololive_official\u2069"))
    ok.tap(_find(ok, "Video 1, 50K views"))
    assert ok.state == "seed_playback"
    assert [e.text for e in ok.elements() if e.resource_id.endswith("title")] == ["hololive production"]


# ---------------------------------------------------------------------------
# YouTube: filter state, rows, feed shell, creator precedence
# ---------------------------------------------------------------------------

def _yt_results() -> list[Element]:
    return [
        _el(desc="Navigate up", bounds=(0, 108, 168, 252)),
        _el(text="hololive", rid=YT + "search_query", bounds=(168, 132, 672, 228)),
        _el(desc="More options", bounds=(960, 108, 1080, 252)),
        _el(desc="First Collab - 54 seconds - Go to channel Ahoy VTuber Ch. - play video", bounds=(0, 252, 1080, 1075)),
        _el(desc="Karaoke - 2 minutes - Go to channel hololive English - play video", bounds=(0, 1100, 1080, 1900)),
        _el(desc="Home", bounds=(0, 2196, 270, 2340), selected=True),
        _el(desc="Shorts", bounds=(270, 2196, 540, 2340)),
        _el(desc="You", bounds=(810, 2196, 1080, 2340)),
    ]


def _yt_channel_results() -> list[Element]:
    return [
        _el(desc="Navigate up", bounds=(0, 108, 168, 252)),
        _el(text="hololive", rid=YT + "search_query", bounds=(168, 132, 672, 228)),
        _el(desc="More options", bounds=(960, 108, 1080, 252)),
        _el(desc="Go to channel", bounds=(36, 312, 252, 528)),
        _el(desc="Subscribe to hololive English.", rid=YT + "subscribe_button", bounds=(36, 564, 528, 684)),
        _el(desc="View Channel", bounds=(552, 564, 1044, 684)),
        _el(desc="Home", bounds=(0, 2196, 270, 2340), selected=True),
        _el(desc="Shorts", bounds=(270, 2196, 540, 2340)),
    ]


def _yt_channel_profile(name: str, handle: str) -> list[Element]:
    return [
        _el(desc="Navigate up", bounds=(0, 108, 168, 252)),
        _el(desc=name, bounds=(177, 534, 904, 648), clickable=False),
        _el(desc=f"@{handle}", bounds=(240, 660, 620, 714), clickable=False),
        _el(desc=f"Subscribe to {name}.", rid=YT + "subscribe_button", bounds=(48, 756, 1032, 876)),
        _el(desc="Home", rid=YT + "tabs_bar_text_tab_view", bounds=(48, 900, 192, 1044)),
        _el(desc="Videos", rid=YT + "tabs_bar_text_tab_view", bounds=(192, 900, 412, 1044)),
        _el(desc="Shorts", rid=YT + "tabs_bar_text_tab_view", bounds=(412, 900, 628, 1044)),
        _el(desc="Home", bounds=(0, 2196, 270, 2340), selected=True),
        _el(desc="Shorts", bounds=(270, 2196, 540, 2340)),
    ]


def _yt_session(tmp_path: Path, frames: list[list[Element]]) -> nr.CapturedSessionIndex:
    return _capture(tmp_path, "youtube", frames, [{"t": "search", "query": "hololive", "ok": True}])


def test_yt_channel_row_parts_resolve_by_the_named_channel_in_their_band(tmp_path: Path) -> None:
    session = _yt_session(
        tmp_path, [_yt_channel_results(), _yt_channel_profile("hololive English", "hololiveenglish")]
    )
    # Positive: View Channel (same band as its Subscribe name) and the nameless avatar link both open it.
    for label in ("View Channel", "Go to channel"):
        screen = _screen(session)
        screen.tap(_find(screen, label))
        assert screen.state == "creator_profile", label
    # Negative: the same captured profile does not open for another channel's row.
    other = _yt_session(
        tmp_path / "other", [_yt_channel_results(), _yt_channel_profile("Ahoy VTuber Ch.", "ahoyvtuber")]
    )
    screen = _screen(other)
    screen.tap(_find(screen, "View Channel"))
    assert screen.state == "results_top"
    assert any("row_not_captured" in m for m in screen.missing_transitions)


def test_yt_nameless_channel_link_is_unreadable_not_guessed(tmp_path: Path) -> None:
    results = [e for e in _yt_channel_results() if not e.desc.startswith("Subscribe to")]
    session = _yt_session(tmp_path, [results, _yt_channel_profile("hololive English", "hololiveenglish")])
    screen = _screen(session)
    screen.tap(_find(screen, "View Channel"))
    assert screen.state == "results_top"
    assert any("unreadable" in m for m in screen.missing_transitions)


def test_yt_bottom_shorts_tab_is_not_a_filter_chip(tmp_path: Path) -> None:
    filtered = _yt_results()
    session = _yt_session(tmp_path, [_yt_results(), _yt_filter_sheet_shell(), filtered])
    screen = _screen(session)
    nav = next(e for e in screen.elements() if e.desc == "Shorts" and e.center[1] > 2460 * 0.84)
    screen.tap(nav)
    assert not _transitioned_to(screen, "results_filtered")
    assert screen.state == "results_top"


def _yt_filter_sheet_shell() -> list[Element]:
    return [
        _el(text="Search filters", rid=YT + "title", bounds=(108, 402, 606, 483), clickable=False),
        _el(text="Type", rid=YT + "label", bounds=(180, 580, 396, 637), clickable=False),
        _el(text="All", rid=YT + "spinner_dropdown_item", bounds=(420, 537, 888, 681), clickable=False),
        _el(text="Apply", rid=YT + "apply", bounds=(744, 1974, 948, 2094)),
    ]


def _yt_picker() -> list[Element]:
    names = ["All", "Videos", "Shorts", "Channels", "Playlists", "Movies"]
    return [
        _el(text=n, rid=YT + "spinner_dropdown_item", bounds=(420, 537 + 144 * i, 888, 681 + 144 * i))
        for i, n in enumerate(names)
    ]


def _yt_sheet(value: str) -> list[Element]:
    sheet = _yt_filter_sheet_shell()
    sheet[2] = _el(text=value, rid=YT + "spinner_dropdown_item", bounds=(420, 537, 888, 681), clickable=False)
    return sheet


def _yt_menu() -> list[Element]:
    return [
        _el(text="Search filters", rid=YT + "title", bounds=(528, 147, 1020, 212)),
        _el(text="Help & feedback", rid=YT + "title", bounds=(528, 291, 1020, 356)),
    ]


def _yt_filtered_results() -> list[Element]:
    return [
        _el(desc="Navigate up", bounds=(0, 108, 168, 252)),
        _el(text="hololive", rid=YT + "search_query", bounds=(168, 132, 672, 228)),
        _el(desc="More options", bounds=(960, 108, 1080, 252)),
        _el(desc="Channel result - Go to channel hololive English - play video", bounds=(0, 252, 1080, 1075)),
    ]


def test_yt_sheet_after_picker_is_selected_even_with_a_cleared_selected_flag(tmp_path: Path) -> None:
    # Live shape (r3_yt): the dropdown keeps selected=False after the picker chose "Channels".
    session = _yt_session(
        tmp_path,
        [_yt_results(), _yt_menu(), _yt_sheet("All"), _yt_picker(), _yt_sheet("Channels"), _yt_filtered_results()],
    )
    sheets = session.surfaces.get("yt_filter_sheet", [])
    selected = session.surfaces.get("yt_filter_sheet_selected", [])
    assert [f.name for f in sheets] == ["screen-0003"]
    assert [f.name for f in selected] == ["screen-0005"]
    assert [f.name for f in session.surfaces.get("results_filtered", [])] == ["screen-0006"]


def test_yt_picker_refuses_a_type_the_capture_never_selected(tmp_path: Path) -> None:
    session = _yt_session(
        tmp_path,
        [_yt_results(), _yt_menu(), _yt_sheet("All"), _yt_picker(), _yt_sheet("Channels"), _yt_filtered_results()],
    )

    def to_picker() -> nr.CaptureSessionScreen:
        screen = _screen(session)
        screen.tap(_find(screen, "More options"))
        screen.tap(_find(screen, "Search filters"))
        screen.tap(_find(screen, "All"))
        assert screen.state == "yt_filter_type_picker"
        return screen

    wrong = to_picker()
    wrong.tap(_find(wrong, "Shorts"))
    assert wrong.state == "yt_filter_type_picker"
    assert any("type_not_captured:shorts" in m for m in wrong.missing_transitions)
    unfiltered = to_picker()
    unfiltered.tap(_find(unfiltered, "All"))
    assert unfiltered.state == "yt_filter_type_picker"
    ok = to_picker()
    ok.tap(_find(ok, "Channels"))
    assert ok.state == "yt_filter_sheet_selected"
    ok.tap(_find(ok, "Apply"))
    assert ok.state == "results_filtered"


def test_yt_apply_is_blocked_on_the_all_sheet_even_after_a_picker_frame(tmp_path: Path) -> None:
    session = _yt_session(
        tmp_path,
        [_yt_results(), _yt_menu(), _yt_sheet("All"), _yt_picker(), _yt_sheet("All"), _yt_filtered_results()],
    )
    assert "yt_filter_sheet_selected" not in session.surfaces
    screen = _screen(session)
    screen.tap(_find(screen, "More options"))
    screen.tap(_find(screen, "Search filters"))
    screen.tap(_find(screen, "Apply"))
    assert screen.state == "yt_filter_sheet"
    assert not _transitioned_to(screen, "results_filtered")


def _yt_shorts_player(*, with_shell: bool) -> list[Element]:
    els = [
        _el(rid=YT + "reel_watch_player", bounds=(0, 0, 1080, 2196), clickable=False),
        _el(rid=YT + "reel_player_overlay_root", bounds=(0, 0, 1080, 2196), clickable=False),
        _el(rid=YT + "reel_time_bar", bounds=(0, 2120, 1080, 2196), clickable=False),
        _el(desc="Pause video", rid=YT + "reel_play_pause_button", bounds=(440, 1050, 640, 1250)),
        _el(desc="Subscribe to @PebbleSonaa.", bounds=(504, 1854, 737, 1950)),
        _el(text="I Challenged Biboo to Edit Her Own Clips", bounds=(48, 1986, 888, 2040), clickable=False),
        _el(desc="like this video along with 5 thousand other people", bounds=(888, 1104, 1080, 1284)),
        _el(desc="Remix", bounds=(888, 1824, 1080, 2004)),
        _el(desc="Home", bounds=(0, 2196, 270, 2340)),
        _el(desc="Shorts", bounds=(270, 2196, 540, 2340), selected=True),
    ]
    if with_shell:
        els += [
            _el(desc="Search", bounds=(804, 120, 924, 240)),
            _el(desc="More actions", bounds=(948, 120, 1068, 240)),
        ]
    return els


def test_yt_shorts_header_marks_the_organic_feed_and_its_absence_marks_a_seed(tmp_path: Path) -> None:
    session = _yt_session(
        tmp_path, [_yt_results(), _yt_shorts_player(with_shell=False), _yt_shorts_player(with_shell=True)]
    )
    assert [f.name for f in session.seed_playback] == ["screen-0002"]
    assert [f.name for f in session.feed_sample] == ["screen-0003"]


def test_yt_creator_shorts_tab_with_bottom_home_is_never_the_feed(tmp_path: Path) -> None:
    creator = _yt_channel_profile("hololive English", "hololiveenglish")
    for e in creator:
        if e.desc == "Shorts" and e.resource_id.endswith("tabs_bar_text_tab_view"):
            e.selected = True
    session = _yt_session(tmp_path, [_yt_results(), creator])
    assert [f.name for f in session.surfaces.get("creator_shorts", [])] == ["screen-0002"]
    assert session.feed_sample == []


# ---------------------------------------------------------------------------
# Feed phase: a failed feed tab must never sample seed playback
# ---------------------------------------------------------------------------

def _ig_feed_session(tmp_path: Path, *, with_feed: bool) -> nr.CapturedSessionIndex:
    frames = [
        _ig_results(),
        _ig_profile("kobokanaeru", "Kobo Kanaeru (x)"),
        _ig_player("kobokanaeru", "natori propose cover"),
    ]
    session = _ig_session(tmp_path, frames)
    if with_feed:
        feed = nr.FrameEntry(name="screen-0009", index=9, elements=_ig_player("unrelated", "organic clip"))
        feed.elements.append(_el(desc="Reels", bounds=(400, 2300, 600, 2440), selected=True))
        session.feed_sample.append(feed)
    return session


def _to_seed_playback(screen: nr.CaptureSessionScreen) -> None:
    screen.tap(_find(screen, "kobokanaeru"))
    screen.tap(next(e for e in screen.elements() if e.desc.startswith("Reel by")))
    assert screen.state == "seed_playback"


def test_ig_failed_feed_tab_withholds_seed_frames_from_the_feed_sampler(tmp_path: Path) -> None:
    session = _ig_feed_session(tmp_path, with_feed=False)
    screen = _screen(session)
    _to_seed_playback(screen)
    screen.in_feed_phase = True
    screen.tap(_el(desc="Reels", bounds=(400, 2300, 600, 2440)))
    assert screen.state == "seed_playback"
    assert any("seed_playback->feed_sample" in m for m in screen.missing_transitions)
    assert screen.elements() == [], "a seed frame must not be read as an organic feed position"
    screen.swipe_curve(None)
    assert screen.seed_playback_idx == 0
    assert screen.elements() == []


def test_ig_feed_tab_with_a_captured_feed_enters_it_and_stops_withholding(tmp_path: Path) -> None:
    session = _ig_feed_session(tmp_path, with_feed=True)
    screen = _screen(session)
    _to_seed_playback(screen)
    screen.in_feed_phase = True
    screen.tap(_el(desc="Reels", bounds=(400, 2300, 600, 2440)))
    assert screen.state == "feed_sample"
    assert screen.feed_nav_failed is False
    authors = [e.text for e in screen.elements() if e.resource_id.endswith("clips_author_username")]
    assert authors == ["unrelated"]


def test_feed_phase_swipe_never_scrolls_a_non_feed_surface(tmp_path: Path) -> None:
    results_a = _ig_results()
    results_b = _ig_results() + [_el(text="extra row", bounds=(243, 900, 500, 950))]
    session = _ig_session(tmp_path, [results_a, results_b])
    assert len(session.surfaces["results_accounts"]) == 2
    screen = _screen(session)
    screen.swipe_up()
    assert screen.page_idx == 1, "outside the feed phase a swipe scrolls the results"
    fresh = _screen(session)
    fresh.in_feed_phase = True
    fresh.swipe_up()
    assert fresh.page_idx == 0
    assert any("feed_swipe:results_accounts" in m for m in fresh.missing_transitions)


# ---------------------------------------------------------------------------
# Reports keep recorded, simulated and missing evidence apart
# ---------------------------------------------------------------------------

def test_replay_report_keeps_missing_transitions_out_of_recorded_and_metrics(tmp_path: Path) -> None:
    cap = tmp_path / "20261215-170000-000009-instagram-evidence_split"
    cap.mkdir()
    (cap / "events.json").write_text(json.dumps([{"t": "search", "query": "Kobo Kanaeru", "ok": True}]), encoding="utf-8")
    for number, frame in enumerate([_ig_home(), _ig_input_with_suggestions(), _ig_results()], 1):
        _dump(cap / f"screen-{number:04d}.json", frame)
    result = nr.replay_probe_capture(cap, "unit", sample_feed=0)
    assert result["evidence_kind"] == "observed"
    assert result["recorded"]["verified_credit"] == 0
    assert result["recorded"]["searches"] == 1
    assert isinstance(result["checkpoints"]["missing_transitions"], list)
    assert result["metrics"]["niche_watches"] == 0
    assert result["passed"] is False

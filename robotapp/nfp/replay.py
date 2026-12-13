"""[NFP] Replay suite: one fake-phone test per past failure class. One command prints pass/fail per class.

    python -m robotapp.nfp.replay            # all classes
    python -m robotapp.nfp.replay -k yt_     # classes whose id contains the text

Every class of `robotapp/nfp/classes.py` maps to pytest node ids below. A test replays the screens of the
incident (XML dumps in `tests/fixtures/` or the element lists copied from the incident bundles) against the real
poster code on the fake phone. A class passes only when it has at least one test and all its tests pass; a class
with no test, or a test id that does not exist, FAILS the suite. Exit code 0 only when every class passes.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

from .classes import CLASSES

REPO = Path(__file__).resolve().parents[2]

M13 = "tests/test_morning_run_2026_12_13.py::"
M12 = "tests/test_morning_run_2026_12_12.py::"
M10 = "tests/test_morning_run_2026_12_10.py::"
NFP = "tests/test_nfp_replay.py::"

REPLAY_MAP: dict[str, tuple[str, ...]] = {
    # --- the press happened; a later step was not proven ---------------------------------------------------------
    "yt_link_share_sheet": (
        M13 + "test_a_retry_that_starts_on_the_channel_page_does_not_look_for_the_you_page",
        M13 + "test_a_retry_that_starts_on_a_short_player_opens_the_you_tab_and_then_the_channel",
        M13 + "test_the_share_sheet_is_found_when_the_first_tap_misses",
        M13 + "test_the_share_sheet_gives_up_after_three_tries_and_says_so",
        M12 + "test_the_youtube_link_read_never_taps_a_history_row_when_the_channel_entry_is_missing",
        M12 + "test_the_youtube_link_read_backs_out_of_the_watch_history",
        "tests/test_youtube_flow.py::test_read_link_uses_view_channel_more_actions_and_search_paste_fallback",
    ),
    "ig_link_menu": (
        M10 + "test_instagram_read_link_handles_post_share_reel_viewer_and_unicode_ellipsis",
        "tests/test_instagram_flow.py::test_read_link_does_not_dismiss_share_sheet_and_falls_back_to_share_button",
        "tests/test_instagram_flow.py::test_link_read_retries_after_engage_when_reel_still_uploading",
        "tests/test_instagram_old_link.py",
        NFP + "test_the_reel_viewer_opens_with_the_paper_plane_never_the_caption_more",
        NFP + "test_the_profile_page_has_no_reel_opener_so_options_and_share_profile_are_never_tapped",
        NFP + "test_a_profile_link_is_never_recorded_as_a_posts_link",
        NFP + "test_only_the_link_of_one_post_is_accepted",
    ),
    "tt_link_profile": (
        M12 + "test_tiktok_link_read_backs_out_of_the_search_page_before_it_opens_the_profile",
        "tests/test_post_flow.py::test_the_drafts_row_is_skipped_and_the_video_behind_it_read",
        "tests/test_post_flow.py::test_the_press_happens_once_and_the_link_is_read",
        NFP + "test_a_video_of_another_author_is_not_this_accounts_post",
        NFP + "test_two_short_links_of_one_post_have_the_same_identity",
        NFP + "test_the_public_profile_gives_the_post_made_after_the_press_and_waits_for_it",
        NFP + "test_the_public_profile_never_returns_an_older_video_as_the_new_post",
    ),
    "ig_share_unconfirmed": (
        M13 + "test_the_share_wait_never_presses_back_on_the_reel_editor",
        M13 + "test_the_share_wait_answers_the_discard_draft_dialog_with_keep_editing",
        "tests/test_upload_watch.py::test_instagram_wait_shared_waits_for_posting_banner_on_home_before_returning",
        NFP + "test_a_dead_vpn_before_the_post_stops_the_sitting_before_any_press",
        NFP + "test_a_vpn_that_is_up_lets_the_press_go_on_and_the_app_is_brought_back_from_sfa",
        NFP + "test_the_vpn_gate_never_relaunches_the_app_over_a_play_sheet",
        NFP + "test_the_owner_user_has_no_vpn_gate",
    ),
    "tt_post_unconfirmed": (
        "tests/test_upload_watch.py::test_tiktok_wait_uploaded_waits_for_notification_and_extends_while_bytes_move",
        "tests/test_upload_watch.py::test_tiktok_wait_uploaded_exits_on_sticky_100_percent_despite_feed_acks",
        "tests/test_upload_watch.py::test_tiktok_post_never_retries_wait_uploaded_on_timeout",
        "tests/test_tiktok_recovery.py::test_not_published_escapes_step_runner_and_reports_unsure",
        "tests/test_post_flow.py::test_a_press_that_published_nothing_says_so",
    ),
    "yt_upload_unconfirmed": (
        "tests/test_upload_watch.py::test_youtube_wait_uploaded_waits_until_notification_clears",
        "tests/test_youtube_recovery.py::test_a_failed_upload_tap_is_recorded_unsure_and_never_repeated",
        "tests/test_youtube_flow.py::test_an_upload_tap_that_starts_nothing_says_so",
    ),
    # --- nothing was pressed -------------------------------------------------------------------------------------
    "signed_out": (
        "tests/test_youtube_recovery.py::test_the_signed_out_fixture_stops_the_brand_with_a_bundle",
        "tests/test_instagram_recovery.py::test_the_logged_out_fixture_stops_the_brand_with_a_bundle",
        "tests/test_instagram_flow.py::test_a_logged_out_app_stops_the_post",
        "tests/test_tiktok_handle_check.py::test_another_account_stops_before_post",
        "tests/test_tiktok_handle_check.py::test_an_unreadable_handle_stops_when_one_is_expected",
    ),
    "home_not_reached": (
        "tests/test_recovery.py::test_a_known_popup_is_closed_and_the_step_runs",
        "tests/test_recovery.py::test_one_pre_post_restart_at_most",
        "tests/test_recovery.py::test_budget_exhaustion_fails_before_post_with_a_bundle",
        "tests/test_tiktok_recovery.py::test_the_continue_editing_fixture_taps_save_draft_and_never_discards",
        "tests/test_instagram_recovery.py::test_the_keep_editing_draft_fixture_starts_new_video_and_never_discards",
        "tests/test_youtube_recovery.py::test_the_draft_picker_fixture_is_closed_and_the_post_continues",
        NFP + "test_the_screen_is_woken_only_when_it_is_off",
    ),
    "g2g_check": (
        "tests/test_g2g.py::test_the_g2g_check_refuses_a_vpn_in_the_owner_user",
        "tests/test_g2g_vpn_check.py::test_a_tunnel_in_the_owner_user_fails",
    ),
    "vpn_slow": (
        "tests/test_vpn_speed.py::test_a_noisy_probe_after_the_rebuild_does_not_skip_the_brand_if_a_later_probe_meets_the_floor",
        "tests/test_vpn_speed.py::test_ensure_vpn_speed_fails_after_one_rebuild_when_still_slow",
    ),
    "transport_offline": (
        "tests/test_adb_relink.py::test_offline_is_retried_once_after_a_relink",
        M12 + "test_a_dropped_link_gets_more_than_one_relink_round",
        "tests/test_transport_resilience.py::test_both_transports_lost_for_2_minutes_stops_sitting_cleanly_without_force_stop",
        NFP + "test_cooling_stops_waiting_when_the_phone_is_no_longer_cooling",
        NFP + "test_cooling_keeps_waiting_while_the_phone_still_falls_and_ends_at_the_target",
    ),
    "tt_gallery_length": (
        "tests/test_tiktok_recovery.py::test_gallery_multi_video_fixture_picks_matching_duration_and_taps_next",
        "tests/test_post_flow.py::test_a_wrong_length_video_is_refused_before_the_press",
    ),
    "ig_caption_field": (
        M10 + "test_all_three_posters_retap_field_on_focus_lost_error",
        "tests/test_instagram_recovery.py::test_a_missing_or_disabled_share_button_fails_before_the_press",
    ),
    "ig_create_missing": (
        "tests/test_instagram_recovery.py::test_the_templates_sheet_fixture_is_closed_with_back_and_continues",
        "tests/test_instagram_recovery.py::test_the_play_edits_sheet_fixture_is_backed_out_without_install",
        "tests/test_instagram_flow.py::test_an_older_build_still_walks_the_reel_sheet",
    ),
    "ig_pre_post_other": (
        "tests/test_instagram_flow.py::test_the_reel_flow_walks_instagram_screens_and_stops_before_share",
        "tests/test_recovery.py::test_a_recoverable_error_is_retried_until_the_screen_is_back",
    ),
    "yt_screen_wait": (
        "tests/test_youtube_flow.py::test_blank_add_details_spinner_waits_until_form_loads",
        "tests/test_youtube_flow.py::test_photo_to_video_trim_screen_fails_fast_before_upload",
        "tests/test_youtube_flow.py::test_open_create_does_not_tap_create_video_when_gallery_is_already_open",
        "tests/test_youtube_recovery.py::test_next_to_details_repicks_video_when_gallery_next_is_disabled",
        "tests/test_youtube_you_tab.py::test_open_you_dismisses_a_late_promo_sheet_then_taps_the_tab",
    ),
    "tt_screen_wait": (
        M12 + "test_the_tiktok_feed_is_not_the_editor_but_the_editor_is",
        M12 + "test_a_status_bar_word_never_hides_the_real_editor",
        M12 + "test_the_share_route_that_ends_on_the_feed_gives_up_so_the_camera_route_can_run",
        M12 + "test_a_chrome_tab_on_top_of_tiktok_is_backed_out_of",
        "tests/test_tiktok_recovery.py::test_editor_signature_rejects_camera_and_gallery_over_camera_xml_fixtures",
        "tests/test_tiktok_recovery.py::test_pick_video_retaps_tile_when_gallery_next_stays_unclickable",
    ),
}


def missing_classes() -> list[str]:
    return [c for c in CLASSES if not REPLAY_MAP.get(c)]


def run(selector: str | None = None) -> int:
    ids = [c for c in CLASSES if not selector or selector in c]
    gaps = [c for c in ids if not REPLAY_MAP.get(c)]
    nodes = sorted({n for c in ids for n in REPLAY_MAP.get(c, ())})
    results: dict[str, str] = {}
    if nodes:
        with tempfile.TemporaryDirectory() as tmp:
            report = Path(tmp) / "junit.xml"
            subprocess.run(
                [sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "-q", f"--junitxml={report}", *nodes],
                cwd=REPO, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
            if report.exists():
                for case in ET.parse(report).getroot().iter("testcase"):
                    status = "pass"
                    if case.find("failure") is not None or case.find("error") is not None:
                        status = "FAIL"
                    elif case.find("skipped") is not None:
                        status = "skip"
                    mod = (case.get("classname") or "").replace(".", "/")
                    results[f"{mod}.py::{case.get('name')}"] = status
                    results.setdefault(f"{mod}.py", "pass")
                    if status != "pass":
                        results[f"{mod}.py"] = "FAIL"

    def verdict(node: str) -> str:
        if node in results:
            return results[node]
        family = [v for k, v in results.items() if k.startswith(node + "[")]  # a parametrized test: all must pass
        if family:
            return "pass" if all(v == "pass" for v in family) else "FAIL"
        if "::" not in node:  # a whole file
            return results.get(node, "missing")
        return "missing"

    width = max((len(c) for c in ids), default=10)
    bad = 0
    print(f"{'class':<{width}}  tests  result")
    for cls in ids:
        tests = REPLAY_MAP.get(cls, ())
        verdicts = [verdict(n) for n in tests]
        ok = bool(tests) and all(v == "pass" for v in verdicts)
        bad += 0 if ok else 1
        note = "" if ok else "  <- " + ("NO TEST" if not tests else
                                        ", ".join(f"{n.split('::')[-1]}={v}" for n, v in zip(tests, verdicts) if v != "pass")[:200])
        print(f"{cls:<{width}}  {len(tests):>5}  {'PASS' if ok else 'FAIL'}{note}")
    print(f"\n{len(ids) - bad}/{len(ids)} classes pass; classes without a test: {len(gaps)}")
    return 0 if bad == 0 else 1


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("-k", dest="selector", help="only classes whose id contains this text")
    return run(ap.parse_args(argv).selector)


if __name__ == "__main__":
    raise SystemExit(main())

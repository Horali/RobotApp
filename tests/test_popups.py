"""The pop-up table and the SAFE/DENY classifier (docs/self-healing.md Stage 2a/2b, Commit 1).

Every rule in `popups.json` is exercised here on a `FakeScreen`, so a wrong label, a missing trigger or
a rule that could press Post is caught before the phone ever sees it.  No phone, no real sleeps.
"""

import json
import re
from pathlib import Path

import pytest

import robotapp.popups as popups
import robotapp.ui as ui
from robotapp.fake import FakeScreen
from robotapp.ui import Element

RULES = popups.load_rules()
RULES_BY_ID = {rule.id: rule for rule in RULES}


def el(text: str = "", desc: str = "", resource_id: str = "") -> Element:
    return Element(text=text, desc=desc, resource_id=resource_id, clickable=True)


def clear(screen: FakeScreen, seen: list[Element], **kw) -> str | None:
    """ui.clear_blockers without sleeping: what the robot's wait loop calls."""
    return ui.clear_blockers(screen, seen, sleep=lambda _s: None, **kw)


# ------------------------------------------------------------------------------- the table itself
def test_the_table_loads_and_holds_every_migrated_rule():
    expected = {
        "android_anr", "android_usb_chooser", "android_usb_ptp", "android_perm_media", "android_perm_notif",
        "play_additional_files", "tiktok_continue_editing", "tiktok_precise_location", "tiktok_add_to_desktop",
        "tiktok_agree_continue", "ig_keep_editing_draft", "ig_templates_sheet", "ig_templates_recommended",
        "ig_one_time_info", "yt_draft_picker", "yt_shorts_consent", "yt_fullscreen_promo",
    }
    assert expected <= set(RULES_BY_ID)


def test_no_rule_can_ever_tap_discard_or_another_publishing_button():
    body = json.loads(popups.RULES_PATH.read_text(encoding="utf-8"))
    for entry in body["rules"]:
        for label in entry.get("labels") or ():
            assert popups.normalize(label) != "discard", entry["id"]
            assert not popups.is_hard_denied_label(label), (entry["id"], label)


def test_a_rule_that_would_tap_discard_is_refused_at_load(tmp_path: Path):
    bad = tmp_path / "popups.json"
    bad.write_text(json.dumps({"rules": [{
        "id": "draft_ask", "platforms": ["instagram"], "match_any": ["keep editing"],
        "action": "tap_label", "labels": ["Discard"],
    }]}), encoding="utf-8")
    with pytest.raises(ValueError, match="destructive"):
        popups.load_rules(bad)


def test_save_draft_is_not_a_generic_safe_dismissal():
    assert "save draft" not in popups.SAFE_DISMISS
    assert "save draft" not in popups.NEGATIVE_SAFE_DISMISS
    owners = [rule.id for rule in RULES if "save draft" in {popups.normalize(x) for x in rule.labels}]
    assert owners == ["tiktok_continue_editing"]


def test_the_deny_list_covers_the_words_the_review_found_missing():
    for word in ("allow", "sign out", "buy", "subscribe", "pay", "report", "block", "discard", "publish"):
        assert word in popups.DENY_WORDS


# ------------------------------------------------------------------------------- Stage 2a, one rule each
def test_anr_taps_wait():
    screen = FakeScreen([el("Wait"), el("TikTok isn't responding")])
    assert clear(screen, screen.current) == "android_anr: wait"
    assert screen.taps == ["Wait"]


def test_usb_chooser_and_ptp_chooser_press_back():
    for seen in ([el("Use USB for"), el("File transfer")], [el("File transfer"), el("PTP")]):
        screen = FakeScreen(seen)
        got = clear(screen, seen)
        assert got in ("android_usb_chooser: back", "android_usb_ptp: back")
        assert screen.taps == ["back"]


def test_media_permission_taps_while_using_the_app():
    seen = [el("Allow TikTok to take pictures and record video?"), el("While using the app"), el("Don't allow")]
    screen = FakeScreen(seen)
    assert clear(screen, seen) == "android_perm_media: while using the app"
    assert screen.taps == ["While using the app"]


def test_a_notification_ask_is_never_taken_for_the_media_ask():
    seen = [el("Allow TikTok to send you notifications?"), el("Allow"), el("Don't allow")]
    screen = FakeScreen(seen)
    assert clear(screen, seen) == "android_perm_notif: don't allow"
    assert screen.taps == ["Don't allow"]


def test_play_additional_files_sheet_dismisses_and_asks_to_leave_play():
    seen = [el("TikTok needs to download additional files"), el("Download from Play"), el("Dismiss update dialog")]
    screen = FakeScreen(seen)
    assert clear(screen, seen, platform="tiktok") == "play_additional_files: dismiss update dialog"
    assert screen.taps == ["Dismiss update dialog"]
    assert RULES_BY_ID["play_additional_files"].after == "leave_play"


def test_play_additional_files_sheet_falls_back_to_back():
    seen = [el("TikTok needs to download additional files"), el("Download from Play")]
    screen = FakeScreen(seen)
    assert clear(screen, seen, platform="tiktok") == "play_additional_files: back"
    assert screen.taps == ["back"]


def test_play_additional_files_sheet_stops_at_its_cap():
    seen = [el("TikTok needs to download additional files"), el("Dismiss")]
    counts: dict[str, int] = {}
    for _ in range(4):
        screen = FakeScreen(seen)
        assert clear(screen, seen, platform="tiktok", counts=counts) == "play_additional_files: dismiss"
    screen = FakeScreen(seen)
    assert clear(screen, seen, platform="tiktok", counts=counts) is None
    assert screen.taps == []
    assert counts["play_additional_files"] == 4


def test_tiktok_continue_editing_saves_the_draft():
    seen = [el("Continue editing this post?"), el("Save draft"), el("Discard")]
    screen = FakeScreen(seen)
    assert clear(screen, seen, platform="tiktok") == "tiktok_continue_editing: save draft"
    assert screen.taps == ["Save draft"]


def test_precise_location_opens_settings_and_comes_back():
    seen = [el("Allow precise location?"), el("Open settings"), el("Allow")]
    screen = FakeScreen(seen)
    assert clear(screen, seen, platform="tiktok") == "tiktok_precise_location: open settings"
    assert screen.taps == ["Open settings", "back"]
    assert RULES_BY_ID["tiktok_precise_location"].after == "resume_app"


def test_add_to_desktop_is_refused():
    seen = [el("Add to desktop?"), el("Add"), el("Cancel")]
    screen = FakeScreen(seen)
    assert clear(screen, seen, platform="tiktok") == "tiktok_add_to_desktop: cancel"
    assert screen.taps == ["Cancel"]


def test_add_to_desktop_falls_back_to_back():
    seen = [el("Add to home screen"), el("Add")]
    screen = FakeScreen(seen)
    assert clear(screen, seen, platform="tiktok") == "tiktok_add_to_desktop: back"
    assert screen.taps == ["back"]


def test_agree_and_continue_needs_its_privacy_words():
    seen = [el("By tapping Agree and continue you accept the Terms of Service"), el("Agree and continue")]
    screen = FakeScreen(seen)
    assert clear(screen, seen, platform="tiktok") == "tiktok_agree_continue: agree and continue"
    assert screen.taps == ["Agree and continue"]


def test_instagram_draft_ask_starts_a_new_video_and_never_discards():
    seen = [el("Keep editing your draft?"), el("Keep editing"), el("Start new video")]
    screen = FakeScreen(seen)
    assert clear(screen, seen, platform="instagram") == "ig_keep_editing_draft: start new video"
    assert screen.taps == ["Start new video"]


def test_instagram_draft_ask_with_only_discard_shown_presses_nothing():
    seen = [el("Keep editing your draft?"), el("Keep editing"), el("Discard")]
    screen = FakeScreen(seen)
    assert clear(screen, seen, platform="instagram") is None
    assert screen.taps == []


def test_instagram_templates_sheet_and_recommended_row_press_back():
    for seen in ([el("Browse"), el("Saved")], [el("Recommended for you")]):
        screen = FakeScreen(seen)
        assert clear(screen, seen, platform="instagram").endswith(": back")
        assert screen.taps == ["back"]


def test_instagram_one_time_info_is_dismissed():
    seen = [el("Your posts will be shared as reels"), el("OK")]
    screen = FakeScreen(seen)
    assert clear(screen, seen, platform="instagram") == "ig_one_time_info: ok"
    assert screen.taps == ["OK"]


def test_youtube_draft_picker_closes_by_description():
    seen = [el(desc="Close draft picker")]
    screen = FakeScreen(seen)
    assert clear(screen, seen, platform="youtube") == "yt_draft_picker: close draft picker"
    assert screen.taps == ["Close draft picker"]


def test_youtube_shorts_consent_taps_i_agree():
    seen = [el("I agree to the Terms of Service"), el("I agree")]
    screen = FakeScreen(seen)
    assert clear(screen, seen, platform="youtube") == "yt_shorts_consent: i agree"
    assert screen.taps == ["I agree"]


def test_youtube_shorts_consent_is_refused_when_a_destructive_word_is_shown():
    seen = [el("I agree to delete my videos"), el("I agree")]
    screen = FakeScreen(seen)
    assert clear(screen, seen, platform="youtube") is None
    assert screen.taps == []


def test_youtube_promo_is_closed_by_its_description():
    seen = [el(desc="Close"), el("Remind me again"), el("Get streaming services")]
    screen = FakeScreen(seen)
    assert clear(screen, seen, platform="youtube") == "yt_fullscreen_promo: close"
    assert screen.taps == ["Close"]


def test_youtube_promo_never_fires_on_another_app_or_without_a_platform():
    # A prefix-only promo X ("Close promo") is not a generic SAFE label, so only Stage 2a could tap it.
    seen = [el(desc="Close promo"), el("Remind me again")]
    for platform in ("instagram", "tiktok", None):
        assert popups.match_known(seen, platform=platform) is None
        screen = FakeScreen(seen)
        assert clear(screen, seen, platform=platform) is None
        assert screen.taps == []


def test_youtube_promo_never_fires_on_the_details_screen():
    seen = [el(desc="Close promo"), el("Add details"), el("Upload Short"), el("Save draft")]
    assert popups.match_known(seen, platform="youtube") is None
    screen = FakeScreen(seen)
    assert clear(screen, seen, platform="youtube") is None
    assert screen.taps == []


def test_youtube_promo_prefix_matches_a_longer_description():
    seen = [el(desc="Close promo"), el("Get streaming services")]
    screen = FakeScreen(seen)
    assert clear(screen, seen, platform="youtube") == "yt_fullscreen_promo: close promo"
    assert screen.taps == ["Close promo"]


def test_save_draft_on_the_youtube_details_screen_is_never_tapped():
    seen = [el("Add details"), el("Save draft"), el("Upload Short"), el("Back")]
    for platform in ("youtube", None):
        screen = FakeScreen(seen)
        assert clear(screen, seen, platform=platform) is None
        assert screen.taps == []


def test_a_rule_for_one_app_never_fires_on_another():
    seen = [el("Continue editing this post?"), el("Save draft")]
    screen = FakeScreen(seen)
    assert clear(screen, seen, platform="instagram") is None
    assert screen.taps == []


# ------------------------------------------------------------------------------- Stage 2b, unknown dialogs
def test_safe_labels_win_in_their_priority_order():
    seen = [el("Something new from TikTok"), el("OK"), el("Not now")]
    screen = FakeScreen(seen)
    assert clear(screen, seen) == "dismissed: not now"
    assert screen.taps == ["Not now"]


def test_cancel_beats_ok():
    seen = [el("Something new from TikTok"), el("OK"), el("Cancel")]
    screen = FakeScreen(seen)
    assert clear(screen, seen) == "dismissed: cancel"


@pytest.mark.parametrize("label", [
    "Post", "Share", "Upload", "Publish", "Discard", "Delete", "Remove", "Allow", "Log out", "Sign out",
    "Buy", "Subscribe", "Pay", "Report", "Block", "Next", "Send", "Confirm", "Install", "Update", "Yes",
])
def test_every_deny_word_is_refused(label):
    seen = [el("Something new"), el(label)]
    screen = FakeScreen(seen)
    assert clear(screen, seen) is None
    assert screen.taps == []


@pytest.mark.parametrize("label", ["Upload Short", "Delete draft", "Share to story", "Subscribe now"])
def test_a_deny_word_inside_a_longer_label_is_refused(label):
    seen = [el("Something new"), el(label)]
    screen = FakeScreen(seen)
    assert clear(screen, seen) is None
    assert screen.taps == []


def test_keep_labels_and_system_navigation_are_never_tapped():
    seen = [el("Share"), el("Overview", resource_id="com.android.systemui:id/overview"), el("Not now")]
    screen = FakeScreen(seen)
    assert clear(screen, seen, keep=("Share",)) == "dismissed: not now"
    assert screen.taps == ["Not now"]


def test_only_system_navigation_and_deny_buttons_press_nothing_by_default():
    seen = [el("Delete"), el("Overview", resource_id="com.android.systemui:id/overview")]
    screen = FakeScreen(seen)
    assert clear(screen, seen) is None
    assert screen.taps == []


def test_deny_context_refuses_ok_and_taps_the_negative_button():
    seen = [el("Discard changes?"), el("OK"), el("Cancel")]
    screen = FakeScreen(seen)
    assert clear(screen, seen) == "dismissed: cancel"
    assert screen.taps == ["Cancel"]


def test_deny_context_refuses_got_it_and_falls_back_to_back():
    seen = [el("Delete this post?"), el("Got it"), el("Delete")]
    screen = FakeScreen(seen)
    assert clear(screen, seen, fallback_back=True) == "unknown dialog: back"
    assert screen.taps == ["back"]


def test_a_benign_dialog_still_taps_ok():
    seen = [el("New feature available"), el("OK")]
    screen = FakeScreen(seen)
    assert clear(screen, seen) == "dismissed: ok"
    assert screen.taps == ["OK"]


def test_back_fallback_only_when_asked():
    seen = [el("Delete this post?"), el("Delete")]
    screen = FakeScreen(seen)
    assert clear(screen, seen) is None
    assert screen.taps == []
    assert clear(screen, seen, fallback_back=True) == "unknown dialog: back"
    assert screen.taps == ["back"]


def test_allow_unknown_dismiss_false_taps_no_backdrop():
    seen = [el("Choose a cover"), el(desc="Dismiss")]
    screen = FakeScreen(seen)
    assert clear(screen, seen, allow_unknown_dismiss=False) is None
    assert screen.taps == []


def test_on_unknown_hears_about_stage_2b_only():
    heard: list[popups.UnknownDecision] = []
    unknown = [el("Something new"), el("Not now")]
    screen = FakeScreen(unknown)
    assert clear(screen, unknown, on_unknown=heard.append) == "dismissed: not now"
    assert len(heard) == 1 and heard[0].reason == "safe_dismiss" and heard[0].deny_context is False

    known = [el("TikTok isn't responding"), el("Wait")]
    screen = FakeScreen(known)
    assert clear(screen, known, on_unknown=heard.append) == "android_anr: wait"
    assert len(heard) == 1


# ------------------------------------------------------------------------------- the wait loop uses it
def test_wait_for_clears_a_pop_up_then_sees_the_screen(monkeypatch):
    monkeypatch.setattr(ui.time, "sleep", lambda _s: None)
    wanted = ui.Signature(name="editor", any_of=("Next",))
    pop_up = [el("Something new"), el("Not now")]
    editor = [el("Next"), el("Add sound")]

    class Screen:
        def __init__(self):
            self.reads = 0
            self.taps: list[str] = []

        def elements(self):
            self.reads += 1
            return pop_up if self.reads < 3 else editor

        def tap(self, element):
            self.taps.append(element.text)

        def press_back(self):
            self.taps.append("back")

    screen = Screen()
    assert ui.wait_for(screen, wanted, timeout_s=5.0) == editor
    assert screen.taps == ["Not now"]


def test_the_old_discard_tap_is_gone_from_the_source():
    source = Path(ui.__file__).read_text(encoding="utf-8")
    assert not re.search(r'"discard"\s*,\s*"start over"', source)


# ------------------------------------------------------------------------------- global system ANR/crash/overlay self-heal
def test_xos_launcher_anr_prefers_close_app_over_wait():
    seen = [el("XOS Launcher isn't responding"), el("Close app"), el("Wait")]
    screen = FakeScreen(seen)
    assert clear(screen, seen) == "android_xos_anr: close app"
    assert screen.taps == ["Close app"]


def test_xos_launcher_keeps_stopping_closes_app():
    seen = [el("XOS Launcher keeps stopping"), el("App info"), el("Close app")]
    screen = FakeScreen(seen)
    assert clear(screen, seen) == "android_xos_anr: close app"
    assert screen.taps == ["Close app"]


def test_generic_app_keeps_stopping_closes_app():
    seen = [el("Settings keeps stopping"), el("Close app")]
    screen = FakeScreen(seen)
    assert clear(screen, seen) == "android_app_crash: close app"
    assert screen.taps == ["Close app"]


def test_singbox_lockscreen_overlay_taps_denied():
    seen = [el("sing-box requests to display an overlay on the lock screen. Allow?"), el("DENIED"), el("ALLOW")]
    screen = FakeScreen(seen)
    assert popups.auto_dismiss_system_popup(screen, seen, sleep=lambda _s: None) == "tiktok_lockscreen_overlay: denied"
    assert screen.taps == ["DENIED"]


def test_auto_dismiss_system_popup_never_touches_normal_or_post_screens():
    for seen in (
        [el("Post"), el("Drafts"), el("Next")],
        [el("Verify to continue"), el("Drag the slider"), el("Close")],
        [el("Notifications, 9+"), el("Home"), el("Shorts"), el("Cancel")],
        [el("Allow notifications")],  # no safe dismiss button on screen -> never guesses Back
    ):
        screen = FakeScreen(seen)
        assert popups.auto_dismiss_system_popup(screen, seen, sleep=lambda _s: None) is None
        assert screen.taps == []


def test_auto_dismiss_system_popup_clears_notification_and_media_prompts_even_with_statusbar():
    from robotapp.fake import FakePhone, fake_guard

    statusbar = ui.Element(
        text="sing-box notification: 127.0.0.1:50744",
        desc="",
        resource_id="com.android.systemui:id/notification_icon",
        bounds=(0, 0, 100, 60),
        clickable=False,
        enabled=True,
    )
    # 1. Android system notification permission prompt uses direct adb input tap when phone attached.
    phone = FakePhone(guard=fake_guard())
    sys_notif = [
        statusbar,
        ui.Element("Allow TikTok to send you notifications?", "", "", (80, 1700, 1000, 1900), False, True),
        ui.Element("Allow", "", "", (80, 1920, 1000, 2020), True, True),
        ui.Element("Don't allow", "", "", (80, 2040, 1000, 2140), True, True),
    ]
    sc1 = FakeScreen(sys_notif)
    assert popups.auto_dismiss_system_popup(sc1, sys_notif, sleep=lambda _s: None, phone=phone) == "android_perm_notif: don't allow"
    assert "input tap 540 2090" in phone.commands

    # 2. In-app "Allow notifications" / "Turn on notifications" with "Not now" is also auto-healed.
    inapp = [statusbar, el("Allow notifications"), el("Allow"), el("Not now")]
    sc2 = FakeScreen(inapp)
    assert popups.auto_dismiss_system_popup(sc2, inapp, sleep=lambda _s: None) == "android_perm_notif: not now"
    assert sc2.taps == ["Not now"]

    # 3. Media permission dialog is NOT poisoned by SystemUI status bar "notification:" text!
    media = [statusbar, el("Allow TikTok to take pictures and record video?"), el("While using the app"), el("Don't allow")]
    sc3 = FakeScreen(media)
    assert popups.auto_dismiss_system_popup(sc3, media, sleep=lambda _s: None) == "android_perm_media: while using the app"
    assert sc3.taps == ["While using the app"]


def test_u2screen_elements_auto_heals_xos_anr_and_returns_clean_screen(monkeypatch):
    from robotapp.fake import fake_guard

    anr_xml = (
        '<hierarchy>'
        '<node text="XOS Launcher isn\'t responding" content-desc="" resource-id="" bounds="[10,10][500,80]" enabled="true" clickable="false" />'
        '<node text="Close app" content-desc="" resource-id="" bounds="[10,100][200,160]" enabled="true" clickable="true" />'
        '<node text="Wait" content-desc="" resource-id="" bounds="[210,100][400,160]" enabled="true" clickable="true" />'
        '</hierarchy>'
    )
    clean_xml = (
        '<hierarchy>'
        '<node text="Start" content-desc="" resource-id="" bounds="[100,500][300,600]" enabled="true" clickable="true" />'
        '</hierarchy>'
    )
    dumps = [anr_xml, clean_xml]
    tapped: list[str] = []
    force_stopped: list[str] = []

    class DummyDevice:
        def dump_hierarchy(self):
            return dumps.pop(0) if dumps else clean_xml

    monkeypatch.setattr(popups.time, "sleep", lambda _s: None)
    monkeypatch.setattr(ui, "_force_stop_xos_launcher", lambda serial, **kw: force_stopped.append(serial))

    screen = ui.U2Screen(DummyDevice(), guard=fake_guard(), serial="0953925324001286")
    monkeypatch.setattr(screen, "tap", lambda e: tapped.append(e.text))

    els = screen.elements()
    assert [e.text for e in els] == ["Start"]
    assert tapped == ["Close app"]
    assert force_stopped == ["0953925324001286"]


def test_adb_close_system_dialogs_handles_application_error_and_stops_xos(monkeypatch):
    from robotapp.adb import AdbPhone, XOS_LAUNCHER_PACKAGE
    from robotapp.fake import fake_guard

    phone = AdbPhone(Path("adb"), "0953925324001286", guard=fake_guard())
    focuses = ["mCurrentFocus=Window{123 u11 Application Error: com.transsion.XOSLauncher}", "mCurrentFocus=Window{456 u11 io.nekohasekai.sfa/MainActivity}"]
    cmds: list[str] = []

    monkeypatch.setattr(phone, "focused_window", lambda: focuses.pop(0))
    monkeypatch.setattr(phone, "current_user", lambda: 11)
    monkeypatch.setattr(phone, "shell", lambda cmd, timeout=60: cmds.append(cmd) or "")
    monkeypatch.setattr("robotapp.adb.time.sleep", lambda _s: None)

    closed = phone.close_system_dialogs()
    assert "Application Error" in closed
    assert any(f"am force-stop --user 11 {XOS_LAUNCHER_PACKAGE}" in c for c in cmds)


def test_lockscreen_overlay_uses_direct_adb_input_tap_when_phone_attached():
    from robotapp.fake import FakePhone, fake_guard

    phone = FakePhone(guard=fake_guard())
    seen = [
        ui.Element("sing-box requests to display an overlay on the lock screen. Allow?", "", "", (60, 1800, 1020, 2000), False, True),
        ui.Element("DENIED", "", "", (100, 2060, 420, 2152), True, True),
        ui.Element("ALLOW", "", "", (600, 2060, 944, 2152), True, True),
    ]
    screen = FakeScreen(seen)
    done = popups.auto_dismiss_system_popup(screen, seen, sleep=lambda _s: None, phone=phone)
    assert done == "tiktok_lockscreen_overlay: denied"
    assert screen.taps == []
    assert "input tap 260 2106" in phone.commands


def test_wake_screen_stealth_swipes_away_sticky_keyguard():
    from robotapp.fake import FakePhone, fake_guard
    from robotapp.spaces import wake_screen_stealth

    phone = FakePhone(guard=fake_guard())
    phone.focused_window = lambda: "mCurrentFocus=Window{abc u11 NotificationShade}"
    wake_screen_stealth(phone)
    assert "input keyevent KEYCODE_WAKEUP" in phone.commands
    assert "wm dismiss-keyguard" in phone.commands
    assert "input swipe 540 1900 540 600 250" in phone.commands


def test_cross_platform_play_sheets_and_ocr_savedraft_variant():
    # play_additional_files applies to Instagram and YouTube too, not only TikTok.
    for plat in ("tiktok", "instagram", "youtube"):
        seen = [el("Additional files"), el("Download from Play"), el("Dismiss")]
        screen = FakeScreen(seen)
        assert clear(screen, seen, platform=plat) == "play_additional_files: dismiss"
    # OCR merged "Savedraft" works on TikTok continue editing sheet.
    seen_draft = [el("Continue editing this post?"), el("Savedraft"), el("Discard")]
    screen_d = FakeScreen(seen_draft)
    assert clear(screen_d, seen_draft, platform="tiktok") == "tiktok_continue_editing: savedraft"
    # Instagram Edits Play Store sheet closes with Back + leave_play.
    seen_edits = [el("Edits: Video Editor"), el("Install")]
    m = popups.match_known(seen_edits, platform="instagram")
    assert m is not None and m.rule.id == "play_edits_install" and m.after == "leave_play"



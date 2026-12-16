"""Targeted regression tests for TikTok, YouTube, and Instagram account_guard stability."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from robotapp.fake import FakePhone, fake_guard
from robotapp.journal import Journal
from robotapp.post.tiktok import PROFILE, TikTokPoster
from robotapp.ui import Element, parse_hierarchy_xml
from robotapp.warmup.base import SessionCutoff
from robotapp.warmup.probe_device import PINNED_HANDLES, PINNED_USER, verify_probe_account

FIXTURE_TT_OWN_PROFILE = Path(__file__).resolve().parent / "fixtures" / "warmup_search" / "tt_profile_own.xml"


def _tt_foryou_with_pendant_res_id() -> list[Element]:
    """Exact failure frame from pm_tt_stream_1753 and fx_a2_tt_2 (For You + id/r6y @2131829834)."""
    return [
        Element(text="Following", desc="Following", resource_id="android:id/text1", bounds=(364, 108, 578, 282)),
        Element(text="For You", desc="For You", resource_id="android:id/text1", bounds=(713, 108, 912, 282), selected=True),
        Element(text="", desc="@2131829834", resource_id="com.zhiliaoapp.musically:id/r6y", bounds=(174, 348, 246, 420), clickable=True),
        Element(text="Me + you @othercreator #fyp", resource_id="com.zhiliaoapp.musically:id/desc", bounds=(36, 1881, 840, 1989)),
        Element(text="", resource_id="com.zhiliaoapp.musically:id/video_seek_bar", bounds=(0, 2148, 1080, 2232)),
        Element(text="", desc="Video", resource_id="com.zhiliaoapp.musically:id/long_press_layout", bounds=(0, 0, 1080, 2193), clickable=True),
        Element(text="", desc="Home", resource_id="com.zhiliaoapp.musically:id/osc", bounds=(0, 2193, 216, 2340), clickable=True, selected=True),
        Element(text="", desc="Profile", resource_id="com.zhiliaoapp.musically:id/ose", bounds=(864, 2193, 1080, 2340), clickable=True),
        Element(text="Profile", desc="", resource_id="", bounds=(864, 2284, 1080, 2323), clickable=False),
    ]


def _tt_profile_single_follower(handle: str = "@vtubersclips70") -> list[Element]:
    """Real User 11 profile shape: singular 'Follower' and 'Edit' (NOT 'Followers' / 'Edit profile')."""
    return [
        Element(text=handle, resource_id="com.zhiliaoapp.musically:id/ta5", bounds=(36, 406, 332, 451)),
        Element(text="", desc="Edit", bounds=(214, 194, 326, 306), clickable=True),
        Element(text="Follower", resource_id="com.zhiliaoapp.musically:id/tf5", bounds=(260, 560, 400, 610)),
        Element(text="", desc="Profile menu", bounds=(930, 110, 1050, 230), clickable=True),
        Element(text="", desc="Home", resource_id="com.zhiliaoapp.musically:id/osc", bounds=(0, 2193, 216, 2340), clickable=True),
        Element(text="", desc="Profile", resource_id="com.zhiliaoapp.musically:id/ose", bounds=(864, 2193, 1080, 2340), clickable=True, selected=True),
    ]


def test_tiktok_profile_signature_and_poster_ignore_foryou_pendant_resource_id(monkeypatch):
    """Regression for pm_tt_stream_1753 & fx_a2_tt_2: never treat @2131829834 on For You as a handle."""
    foryou = _tt_foryou_with_pendant_res_id()
    own_profile = parse_hierarchy_xml(FIXTURE_TT_OWN_PROFILE.read_text(encoding="utf-8"))
    assert PROFILE.matches(foryou) is False
    assert PROFILE.matches(own_profile) is True
    assert TikTokPoster._is_profile_tree(foryou) is False
    assert TikTokPoster._is_profile_tree(own_profile) is True
    assert TikTokPoster._extract_profile_handle(own_profile) == "@vtubersclips70"

    # First tap stays on For You (swallowed cold-start tap); second tap opens Profile -> must succeed.
    state = {"taps": 0}
    tapped_clickable: list[bool] = []

    class FlakyTTScreen:
        def size(self):
            return (1080, 2460)

        def elements(self):
            return own_profile if state["taps"] >= 2 else foryou

        def tap(self, el):
            tapped_clickable.append(bool(el.clickable))
            state["taps"] += 1

        def press_back(self):
            pass

    clock = {"t": 0.0}

    def fake_sleep(s):
        clock["t"] += max(0.2, float(s))

    monkeypatch.setattr("robotapp.post.tiktok.time.sleep", fake_sleep)
    monkeypatch.setattr("robotapp.ui.time.sleep", fake_sleep)
    monkeypatch.setattr("robotapp.ui.time.monotonic", lambda: clock["t"])
    poster = TikTokPoster(FakePhone(guard=fake_guard()), FlakyTTScreen(), Journal(Path(":memory:")), "job-tt", user=11)
    assert poster._handle(expected="vtubersclips70") == "@vtubersclips70"
    assert all(tapped_clickable)


def test_verify_probe_account_tiktok_retries_profile_tap_and_rejects_wrong_handle(monkeypatch):
    clock = {"t": 0.0}

    def fake_sleep(s):
        clock["t"] += max(0.2, float(s))

    monkeypatch.setattr("robotapp.ui.time.sleep", fake_sleep)
    monkeypatch.setattr("robotapp.ui.time.monotonic", lambda: clock["t"])
    foryou = _tt_foryou_with_pendant_res_id()
    for profile_handle, should_pass in (("@vtubersclips70", True), ("@wrongtt99", False)):
        profile = _tt_profile_single_follower(profile_handle)
        state = {"taps": 0, "returned": False}

        class ProbeTTScreen:
            def size(self):
                return (1080, 2460)

            def elements(self, *, force_ocr=False):
                return profile if state["taps"] >= 2 else foryou

            def tap(self, _el):
                state["taps"] += 1

            def press_back(self):
                pass

        screen = ProbeTTScreen()
        phone = SimpleNamespace(shell=lambda cmd: str(PINNED_USER) if cmd == "am get-current-user" else "")
        driver = SimpleNamespace(phone=phone, screen=screen, check_environment=lambda _e=None: None, sleep=lambda _s: None)
        worker = SimpleNamespace(
            spec=SimpleNamespace(platform="tiktok", user=PINNED_USER, account_handle=PINNED_HANDLES["tiktok"]),
            driver=driver,
            phone=phone,
            screen=screen,
            poster=SimpleNamespace(_tap_nav=lambda _lbl: False),
            _return_to_foryou=lambda: state.__setitem__("returned", True),
        )

        if should_pass:
            assert verify_probe_account(worker) == "@vtubersclips70"
            assert state["returned"] is True
        else:
            with pytest.raises(SessionCutoff) as exc:
                verify_probe_account(worker)
            assert exc.value.reason_code == "account_guard"
            assert state["returned"] is False


def test_verify_probe_account_youtube_handles_ocr_only_edit_channel_and_accounts_sheet_fallback():
    """Regression for stale `current` bug in probe_device.py:1069 + Accounts sheet read-only fallback."""
    # Case 1: Edit channel & @handle appear ONLY in OCR elements (not in pre-OCR `current`).
    you_no_handle = [
        Element(text="VTubers Clips", bounds=(40, 200, 400, 260)),
        Element(text="View channel", bounds=(40, 340, 320, 400), clickable=True),
        Element(desc="Home", bounds=(20, 2220, 200, 2380), clickable=True),
    ]
    channel_blank_a11y = [Element(text="VTubers Clips", bounds=(180, 140, 510, 210))]
    channel_ocr = [
        *channel_blank_a11y,
        Element(text="Edit channel", resource_id="vision:ocr", bounds=(720, 980, 955, 1030)),
        Element(text="@ vtubersclips90", resource_id="vision:ocr", bounds=(312, 700, 720, 750)),
    ]
    nav = {"page": "you", "backs": 0, "home": 0}

    class YTScreen:
        def size(self):
            return (1080, 2460)

        def elements(self):
            return channel_blank_a11y if nav["page"] == "channel" else you_no_handle

        def press_back(self):
            nav["backs"] += 1
            nav["page"] = "you"

    screen = YTScreen()
    phone = SimpleNamespace(shell=lambda cmd: str(PINNED_USER) if cmd == "am get-current-user" else "")

    def safe_tap(el):
        if el.says("View channel"):
            nav["page"] = "channel"
            return True
        if el.says("Home"):
            nav["home"] += 1
            return True
        return False

    driver = SimpleNamespace(phone=phone, screen=screen, check_environment=lambda _e=None: None, safe_tap=safe_tap, sleep=lambda _s: None)
    worker = SimpleNamespace(
        spec=SimpleNamespace(platform="youtube", user=PINNED_USER, account_handle=PINNED_HANDLES["youtube"]),
        driver=driver,
        phone=phone,
        screen=screen,
        poster=SimpleNamespace(_open_you=lambda: None, _channel_in=lambda _e, _h: "VTubers Clips", _clear_dialog=lambda _e: False, _back_to_feed=lambda: None),
        _with_optional_ocr=lambda fn: (fn(channel_ocr), channel_ocr, True),
    )
    assert verify_probe_account(worker) == "@vtubersclips90"
    assert nav["backs"] == 1
    assert nav["home"] == 1

    # Case 2: Both You tab and View channel omit handle -> read-only Accounts sheet confirms and closes with Back.
    nav2 = {"page": "you", "backs": 0}
    you_with_accounts = [
        Element(text="VTubers Clips", bounds=(40, 200, 400, 260)),
        Element(text="Accounts", desc="Accounts", bounds=(40, 460, 320, 520), clickable=True),
        Element(desc="Home", bounds=(20, 2220, 200, 2380), clickable=True),
    ]
    accounts_sheet = [
        Element(text="@vtubersclips90", resource_id="com.google.android.youtube:id/channel_handle", bounds=(200, 400, 600, 460)),
    ]

    class YTAccountsScreen:
        def size(self):
            return (1080, 2460)

        def elements(self):
            return accounts_sheet if nav2["page"] == "accounts" else you_with_accounts

        def press_back(self):
            nav2["backs"] += 1
            nav2["page"] = "you"

    screen2 = YTAccountsScreen()

    def safe_tap2(el):
        if el.says("Accounts"):
            nav2["page"] = "accounts"
            return True
        return True

    driver2 = SimpleNamespace(phone=phone, screen=screen2, check_environment=lambda _e=None: None, safe_tap=safe_tap2, sleep=lambda _s: None)
    worker2 = SimpleNamespace(
        spec=SimpleNamespace(platform="youtube", user=PINNED_USER, account_handle=PINNED_HANDLES["youtube"]),
        driver=driver2,
        phone=phone,
        screen=screen2,
        poster=SimpleNamespace(_open_you=lambda: None, _channel_in=lambda _e, _h: "VTubers Clips", _clear_dialog=lambda _e: False, _back_to_feed=lambda: None),
    )
    assert verify_probe_account(worker2) == "@vtubersclips90"
    assert nav2["backs"] == 1


def test_verify_probe_account_instagram_retries_settle_and_uses_ocr_fallback(monkeypatch):
    monkeypatch.setattr("robotapp.ui.time.sleep", lambda _s: None)
    reads = {"n": 0}
    back_calls: list[bool] = []

    class SlowIGScreen:
        def size(self):
            return (1080, 2460)

        def elements(self, *, force_ocr=False):
            reads["n"] += 1
            if force_ocr:
                return [
                    Element(text="horalixscripts8", resource_id="vision:ocr", bounds=(40, 100, 400, 160)),
                    Element(text="Edit profile", bounds=(40, 400, 400, 480)),
                ]
            # Profile matched before action_bar_title hydrated (even after settle read).
            return [Element(text="Edit profile", bounds=(40, 400, 400, 480))]

    screen = SlowIGScreen()
    phone = SimpleNamespace(shell=lambda cmd: str(PINNED_USER) if cmd == "am get-current-user" else "")
    driver = SimpleNamespace(phone=phone, screen=screen, check_environment=lambda _e=None: None, sleep=lambda _s: None)
    worker = SimpleNamespace(
        spec=SimpleNamespace(platform="instagram", user=PINNED_USER, account_handle=PINNED_HANDLES["instagram"]),
        driver=driver,
        phone=phone,
        screen=screen,
        poster=SimpleNamespace(
            _tap_nav=lambda _lbl: True,
            _own_story_handle=lambda _e: None,
            _back_to_feed=lambda initial_elements=None: back_calls.append(True),
        ),
    )
    assert verify_probe_account(worker) == PINNED_HANDLES["instagram"]
    assert back_calls == [True]


def test_verify_probe_account_tiktok_uses_ocr_fallback_only_for_exact_match(monkeypatch):
    clock = {"t": 0.0}
    monkeypatch.setattr("robotapp.ui.time.sleep", lambda s: clock.__setitem__("t", clock["t"] + max(0.2, float(s))))
    monkeypatch.setattr("robotapp.ui.time.monotonic", lambda: clock["t"])

    profile_no_handle = [
        Element(text="", desc="Edit", bounds=(214, 194, 326, 306), clickable=True),
        Element(text="Follower", resource_id="com.zhiliaoapp.musically:id/tf5", bounds=(260, 560, 400, 610)),
        Element(text="", desc="Profile menu", bounds=(930, 110, 1050, 230), clickable=True),
    ]
    for ocr_handle, should_pass in (("@vtubersclips70", True), ("@someoneelse", False)):
        ocr_tree = [*profile_no_handle, Element(text=ocr_handle, resource_id="vision:ocr", bounds=(40, 400, 340, 450))]

        class OcrTTScreen:
            def size(self):
                return (1080, 2460)

            def elements(self, *, force_ocr=False):
                return ocr_tree if force_ocr else profile_no_handle

            def tap(self, _el):
                pass

            def press_back(self):
                pass

        screen = OcrTTScreen()
        phone = SimpleNamespace(shell=lambda cmd: str(PINNED_USER) if cmd == "am get-current-user" else "")
        driver = SimpleNamespace(phone=phone, screen=screen, check_environment=lambda _e=None: None, sleep=lambda _s: None)
        returned = []
        worker = SimpleNamespace(
            spec=SimpleNamespace(platform="tiktok", user=PINNED_USER, account_handle=PINNED_HANDLES["tiktok"]),
            driver=driver,
            phone=phone,
            screen=screen,
            poster=SimpleNamespace(_tap_nav=lambda _lbl: True),
            _return_to_foryou=lambda: returned.append(True),
        )
        if should_pass:
            assert verify_probe_account(worker) == "@vtubersclips70"
            assert returned == [True]
        else:
            with pytest.raises(SessionCutoff) as exc:
                verify_probe_account(worker)
            assert exc.value.reason_code == "account_guard"
            assert returned == []


def test_tiktok_profile_signature_never_matches_editor_or_continue_editing_dialog():
    """Regression for H3: bare 'Edit' must never match EDITOR or trigger false PossiblePublish latch."""
    editor_screen = [
        Element(text="Next", bounds=(700, 2200, 1020, 2320), clickable=True),
        Element(text="Edit", bounds=(900, 300, 1040, 420), clickable=True),
        Element(text="Add sound", bounds=(300, 120, 780, 200), clickable=True),
    ]
    draft_dialog = [
        Element(text="Continue editing this post?", bounds=(100, 900, 980, 1020)),
        Element(text="Save draft", bounds=(100, 1100, 500, 1200), clickable=True),
        Element(text="Edit", bounds=(540, 1100, 980, 1200), clickable=True),
    ]
    assert PROFILE.matches(editor_screen) is False
    assert PROFILE.matches(draft_dialog) is False
    assert TikTokPoster._is_profile_tree(editor_screen) is False
    assert TikTokPoster._is_profile_tree(draft_dialog) is False


def test_youtube_accounts_sheet_rejects_inactive_second_account():
    """Regression for H5: Accounts switcher must never pass when expected handle is an inactive account."""
    nav = {"page": "you", "backs": 0}
    you_with_accounts = [
        Element(text="Wrong Channel", bounds=(40, 200, 400, 260)),
        Element(text="Accounts", desc="Accounts", bounds=(40, 460, 320, 520), clickable=True),
        Element(desc="Home", bounds=(20, 2220, 200, 2380), clickable=True),
    ]
    accounts_sheet = [
        Element(text="@wrongactive", resource_id="com.google.android.youtube:id/channel_handle", bounds=(200, 320, 600, 380)),
        Element(text="Other accounts", bounds=(40, 480, 500, 540)),
        Element(text="@vtubersclips90", resource_id="com.google.android.youtube:id/channel_handle", bounds=(200, 600, 600, 660)),
    ]

    class YTMultiScreen:
        def size(self):
            return (1080, 2460)

        def elements(self):
            return accounts_sheet if nav["page"] == "accounts" else you_with_accounts

        def press_back(self):
            nav["backs"] += 1
            nav["page"] = "you"

    screen = YTMultiScreen()
    phone = SimpleNamespace(shell=lambda cmd: str(PINNED_USER) if cmd == "am get-current-user" else "")

    def safe_tap(el):
        if el.says("Accounts"):
            nav["page"] = "accounts"
            return True
        return True

    driver = SimpleNamespace(phone=phone, screen=screen, check_environment=lambda _e=None: None, safe_tap=safe_tap, sleep=lambda _s: None)
    worker = SimpleNamespace(
        spec=SimpleNamespace(platform="youtube", user=PINNED_USER, account_handle=PINNED_HANDLES["youtube"]),
        driver=driver,
        phone=phone,
        screen=screen,
        poster=SimpleNamespace(_open_you=lambda: None, _channel_in=lambda _e, _h: "Wrong Channel", _clear_dialog=lambda _e: False, _back_to_feed=lambda: None),
    )
    with pytest.raises(SessionCutoff) as exc:
        verify_probe_account(worker)
    assert exc.value.reason_code == "account_guard"
    assert nav["backs"] == 1

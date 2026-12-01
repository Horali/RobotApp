"""The TikTok poster stops before Post when another account is signed in (2026-12-02: G2G posts from
the owner user, where the user's personal accounts also live), and a brand can name its TikTok build."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest  # noqa: E402

from robotapp.post.tiktok import check_handle  # noqa: E402
from robotapp.sitting import Sitting  # noqa: E402


def test_the_same_handle_passes_in_any_case_and_with_or_without_the_at():
    check_handle("@GTwoGChannelClips", "gtwogchannelclips")
    check_handle("@x", "")          # nothing expected: nothing to compare


def test_another_account_stops_before_post():
    with pytest.raises(RuntimeError, match="signed in as @someoneelse"):
        check_handle("@someoneelse", "gtwogchannelclips")


def test_an_unreadable_handle_stops_when_one_is_expected():
    with pytest.raises(RuntimeError, match="could not read"):
        check_handle(None, "gtwogchannelclips")


def test_the_sitting_reads_the_handle_and_the_package():
    s = Sitting.from_json({"proto": 1, "job_id": "j", "user": 0, "tiktok_package": "com.ss.android.ugc.trill",
                           "posts": [{"upload_id": "u", "platform": "tiktok", "video": "x.mp4",
                                      "account_handle": "gtwogchannelclips"}]})
    assert s.tiktok_package == "com.ss.android.ugc.trill"
    assert s.posts[0].expect_handle == "gtwogchannelclips"


def test_the_continue_editing_dialog_is_closed_before_the_handle_is_read(monkeypatch):
    """2026-12-02: a rehearsal's leftover draft put "Continue editing this post?" over the profile."""
    from robotapp.fake import FakeScreen
    from robotapp.post import tiktok
    from robotapp.ui import Element

    class Screen(FakeScreen):
        def tap(self, element):
            super().tap(element)
            if element.text == "Save draft":
                self.show([Element(text="Followers"), Element(text="@timmyclips56")])

    screen = Screen([Element(text="Followers"), Element(text="Continue editing this post?"),
                     Element(text="Save draft"), Element(text="Edit")])
    poster = tiktok.TikTokPoster.__new__(tiktok.TikTokPoster)
    poster.screen = screen
    monkeypatch.setattr(poster, "_tap_nav", lambda label: True, raising=False)
    monkeypatch.setattr(tiktok.time, "sleep", lambda s: None)
    assert poster._handle() == "@timmyclips56"
    assert screen.taps == ["Save draft"]


def test_the_dialog_is_closed_even_when_the_profile_check_times_out(monkeypatch):
    """The dialog hides the whole profile: wait_for(PROFILE) times out under it (2026-12-02 02:47)."""
    from robotapp.fake import FakeScreen
    from robotapp.post import tiktok
    from robotapp.ui import Element

    class Screen(FakeScreen):
        def tap(self, element):
            super().tap(element)
            if element.text == "Save draft":
                self.show([Element(text="Followers"), Element(desc="@timmyclips56")])

    screen = Screen([Element(text="Continue editing this post?"), Element(text="Save draft"), Element(text="Edit")])
    poster = tiktok.TikTokPoster.__new__(tiktok.TikTokPoster)
    poster.screen = screen
    monkeypatch.setattr(poster, "_tap_nav", lambda label: True, raising=False)
    monkeypatch.setattr(tiktok, "wait_for", lambda *a, **k: (_ for _ in ()).throw(tiktok.ScreenTimeout("x")))
    monkeypatch.setattr(tiktok.time, "sleep", lambda s: None)
    assert poster._handle() == "@timmyclips56"


def test_an_unreadable_handle_is_only_a_warning_in_a_brand_space():
    check_handle(None, "timmyclips56", strict=False)
    with pytest.raises(RuntimeError, match="signed in as @someoneelse"):
        check_handle("@someoneelse", "timmyclips56", strict=False)


def test_back_then_profile_again_when_no_save_draft_is_seen(monkeypatch):
    from robotapp.fake import FakeScreen
    from robotapp.post import tiktok
    from robotapp.ui import Element

    class Screen(FakeScreen):
        def press_back(self):
            super().press_back()
            self.show([Element(text="Followers"), Element(text="@gtwogchannelclips")])

    screen = Screen([Element(text="Followers")])
    poster = tiktok.TikTokPoster.__new__(tiktok.TikTokPoster)
    poster.screen = screen
    monkeypatch.setattr(poster, "_tap_nav", lambda label: True, raising=False)
    monkeypatch.setattr(tiktok.time, "sleep", lambda s: None)
    assert poster._handle() == "@gtwogchannelclips"
    assert screen.taps == ["back"]


def test_the_handle_is_read_by_ocr_when_dialogs_hide_it(monkeypatch):
    """2026-12-02 03:16: "Continue editing" + "Add phone" hid @gtwogchannelclips from the tree."""
    from robotapp import leakcheck
    from robotapp.post import tiktok

    poster = tiktok.TikTokPoster.__new__(tiktok.TikTokPoster)
    monkeypatch.setattr(poster, "_handle_from_tree", lambda: None, raising=False)
    poster.screen = None
    monkeypatch.setattr(leakcheck, "_ocr_trace_text", lambda screen: "Continue editing this post? @gtwogchanne1c1ips")
    assert poster._handle("gtwogchannelclips") == "@gtwogchannelclips"
    assert poster._handle("timmyclips56") is None       # a misread never names another account

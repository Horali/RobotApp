"""Regression tests for the 2026-12-08 TikTok double-publish bug (Bug 1).

On 2026-12-08, a stuck Dec 7 upload in Space 10 auto-resumed the moment TikTok opened with VPN up
and went live at 06:03:08 WIB (during step 2 check handle, before step 3 Create at 06:03:11). The
poster never checked upload notifications/banners or latched a sitting-level publish guard, so it
pressed Post again at 06:06:29 and published a duplicate copy.
"""

from __future__ import annotations

from pathlib import Path

from robotapp.fake import FakePhone, FakeScreen, fake_guard
from robotapp.journal import UNSURE, Journal
from robotapp.post.base import PostSpec
from robotapp.post.tiktok import TIKTOK_US, TikTokPoster
from robotapp.ui import Element


def _base_elements() -> list[Element]:
    return [
        Element(text="For You", bounds=(0, 2200, 200, 2300)),
        Element(desc="Create", bounds=(480, 2200, 600, 2320), clickable=True),
        Element(text="Upload", bounds=(900, 2100, 1050, 2200), clickable=True),
        Element(text="Videos", bounds=(0, 200, 200, 300), clickable=True),
        Element(text="1:01", bounds=(100, 400, 200, 450)),
        Element(text="Next", bounds=(900, 2200, 1050, 2320), clickable=True),
        Element(text="Add description", bounds=(100, 1800, 900, 1900), clickable=True),
        Element(text="Post", bounds=(900, 2200, 1050, 2320), clickable=True),
        Element(text="Edit profile", bounds=(100, 300, 400, 350)),
    ]


class _StubTikTokPoster(TikTokPoster):
    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.waited_for_resumed = False

    def _open(self) -> None: ...
    def _handle(self, expected: str = "") -> str:
        return "@speedexpediacli"

    def _pick_video(self, spec) -> None: ...
    def _add_sound_if_asked(self, spec) -> None: ...
    def _write_caption(self, spec) -> None: ...
    def _ensure_public(self) -> None: ...
    def _wait_uploaded(self, video=None) -> None:
        self.waited_for_resumed = True

    def _read_link(self) -> str:
        return "https://www.tiktok.com/@speedexpediacli/video/7716701489422552333"


def _spec() -> PostSpec:
    return PostSpec(
        upload_id="e935f96e",
        platform="tiktok",
        video=Path("Kyv61l2vF6M_304.mp4"),
        length_s=61.0,
        caption="Speed surprised a fan LIVE on stream",
        hashtags=["#IShowSpeed", "#shorts"],
    )


def test_resumed_upload_after_open_stops_before_create_and_never_taps_post(tmp_path: Path) -> None:
    """Exact Dec 8 path: a prior upload resumes once TikTok opens; poster waits and never presses Post."""
    notif_reads = [0]

    class _ResumedUploadPhone(FakePhone):
        def shell(self, command: str, timeout: int = 60) -> str:
            if "dumpsys notification" in command:
                notif_reads[0] += 1
                # Baseline before open app: empty. Once TikTok opens: resumed upload is active!
                if notif_reads[0] == 1:
                    return ""
                return (
                    "NotificationRecord(0x1 pkg=com.zhiliaoapp.musically user=UserHandle{10} id=9)\n"
                    "  android.title=String (TikTok)\n"
                    "  android.text=String (Uploading... 62%)\n"
                )
            return super().shell(command, timeout=timeout)

    j = Journal(tmp_path / "robot.db")
    j.start_job("dec8-job", "sitting")
    screen = FakeScreen(_base_elements())
    latch: set[str] = set()
    poster = _StubTikTokPoster(_ResumedUploadPhone(guard=fake_guard()), screen, j, "dec8-job",
                               package=TIKTOK_US, user=10, publish_latch=latch)
    res = poster.post(_spec())
    j.close()

    assert res.outcome == UNSURE
    assert "refused second publish" in (res.reason or "")
    assert poster.waited_for_resumed is True
    assert TIKTOK_US in latch
    assert "Post" not in screen.taps
    assert "Create" not in screen.taps


def test_newly_completed_upload_during_check_handle_refuses_second_publish(tmp_path: Path) -> None:
    """If the resumed upload finishes during step 2 (06:03:08 WIB), step 3 Create/Post never runs."""
    notif_reads = [0]

    class _FinishedDuringHandlePhone(FakePhone):
        def shell(self, command: str, timeout: int = 60) -> str:
            if "dumpsys notification" in command:
                notif_reads[0] += 1
                # Baseline (1) & after open app (2): clean; after check handle (3): upload completed.
                if notif_reads[0] < 3:
                    return ""
                return (
                    "NotificationRecord(0x2 pkg=com.zhiliaoapp.musically user=UserHandle{10} id=9)\n"
                    "  android.title=String (TikTok)\n"
                    "  android.text=String (Video uploaded)\n"
                )
            return super().shell(command, timeout=timeout)

    j = Journal(tmp_path / "robot.db")
    j.start_job("dec8-job2", "sitting")
    screen = FakeScreen(_base_elements())
    latch: set[str] = set()
    poster = _StubTikTokPoster(_FinishedDuringHandlePhone(guard=fake_guard()), screen, j, "dec8-job2",
                               package=TIKTOK_US, user=10, publish_latch=latch)
    res = poster.post(_spec())
    j.close()

    assert res.outcome == UNSURE
    assert "refused second publish" in (res.reason or "")
    assert TIKTOK_US in latch
    assert "Post" not in screen.taps


def test_sitting_publish_latch_prevents_second_attempt_on_same_package(tmp_path: Path, monkeypatch) -> None:
    """Once any publish is attempted or detected in a sitting, a second attempt in that sitting never taps Post."""
    monkeypatch.setattr("robotapp.post.tiktok.engage", lambda *a, **kw: 0.0)
    j = Journal(tmp_path / "robot.db")
    j.start_job("sit-1", "sitting")
    latch: set[str] = set()

    screen1 = FakeScreen(_base_elements())
    first = _StubTikTokPoster(FakePhone(guard=fake_guard()), screen1, j, "sit-1",
                              package=TIKTOK_US, user=10, publish_latch=latch)
    r1 = first.post(_spec())
    assert r1.outcome == "posted"
    assert screen1.taps.count("Post") == 1
    assert TIKTOK_US in latch

    # Even with a brand-new upload_id, the sitting latch makes a second TikTok publish impossible.
    screen2 = FakeScreen(_base_elements())
    second = _StubTikTokPoster(FakePhone(guard=fake_guard()), screen2, j, "sit-1",
                               package=TIKTOK_US, user=10, publish_latch=latch)
    spec2 = PostSpec(upload_id="second-id", platform="tiktok", video=Path("v2.mp4"), length_s=61.0, caption="x")
    r2 = second.post(spec2)
    j.close()

    assert r2.outcome == UNSURE
    assert "refusing to tap Post again" in (r2.reason or "")
    assert "Post" not in screen2.taps


def test_keyboard_back_leaving_post_screen_to_feed_latches_and_never_taps_post(tmp_path: Path, monkeypatch) -> None:
    """If pressing Back to dismiss the keyboard exits the post screen to the feed, stop as UNSURE."""
    from robotapp.post import tiktok as tt_mod

    monkeypatch.setattr(tt_mod.time, "sleep", lambda _: None)

    class _BackExitsScreen(FakeScreen):
        def __init__(self) -> None:
            super().__init__([
                Element(text="Add description", bounds=(100, 1800, 900, 1900), clickable=True),
                Element(text="Post", bounds=(900, 2200, 1050, 2320), clickable=True),
                Element(text="Clear Text", bounds=(0, 2000, 300, 2100)),
            ])

        def press_back(self) -> None:
            super().press_back()
            self.current = [
                Element(text="For You", bounds=(0, 2200, 200, 2300)),
                Element(text="Following", bounds=(200, 2200, 400, 2300)),
            ]

    j = Journal(tmp_path / "robot.db")
    j.start_job("sit-back", "sitting")
    screen = _BackExitsScreen()
    latch: set[str] = set()
    poster = TikTokPoster(FakePhone(guard=fake_guard()), screen, j, "sit-back",
                          package=TIKTOK_US, user=10, publish_latch=latch)
    try:
        poster._dismiss_keyboard()
        assert False, "expected PossiblePublish"
    except tt_mod.PossiblePublish as exc:
        assert "refusing to tap Post again" in str(exc)
    j.close()
    assert TIKTOK_US in latch
    assert "Post" not in screen.taps


def test_editor_next_leaving_to_feed_latches_and_never_taps_post(tmp_path: Path, monkeypatch) -> None:
    """If tapping Next in editor jumps straight to feed/uploading (quick-post), latch UNSURE and never press Post."""
    from types import SimpleNamespace
    from robotapp import ui as ui_mod
    from robotapp.post import tiktok as tt_mod

    now = [0.0]
    clock = SimpleNamespace(
        monotonic=lambda: now[0],
        sleep=lambda s: now.__setitem__(0, now[0] + s),
        time=lambda: now[0],
    )
    monkeypatch.setattr(tt_mod, "time", clock)
    monkeypatch.setattr(ui_mod, "time", clock)

    class _QuickPostScreen(FakeScreen):
        def __init__(self) -> None:
            super().__init__([
                Element(text="Next", bounds=(900, 2200, 1050, 2320), clickable=True),
                Element(text="Add sound", bounds=(100, 2100, 300, 2200)),
            ])

        def tap(self, element) -> None:
            super().tap(element)
            if element.text == "Next":
                self.current = [
                    Element(text="For You", bounds=(0, 2200, 200, 2300)),
                    Element(text="Uploading...", bounds=(100, 200, 400, 260)),
                ]

    j = Journal(tmp_path / "robot.db")
    j.start_job("sit-quick", "sitting")
    screen = _QuickPostScreen()
    latch: set[str] = set()
    poster = _StubTikTokPoster(FakePhone(guard=fake_guard()), screen, j, "sit-quick",
                               package=TIKTOK_US, user=10, publish_latch=latch)
    try:
        poster._editor_to_post(_spec())
        assert False, "expected PossiblePublish"
    except tt_mod.PossiblePublish as exc:
        assert "refused second publish" in str(exc) or "refusing to tap Post" in str(exc)
    j.close()
    assert TIKTOK_US in latch
    assert "Post" not in screen.taps


def test_instagram_resumed_upload_and_sitting_latch_never_tap_share(tmp_path: Path) -> None:
    """Same double-publish protection on Instagram: a resumed Reel upload stops before Create/Share."""
    from robotapp.post.instagram import INSTAGRAM, InstagramPoster

    notif_reads = [0]

    class _ResumedIGPhone(FakePhone):
        def shell(self, command: str, timeout: int = 60) -> str:
            if "dumpsys notification" in command:
                notif_reads[0] += 1
                if notif_reads[0] == 1:
                    return ""
                return (
                    "NotificationRecord(0x1 pkg=com.instagram.android user=UserHandle{10} id=5)\n"
                    "  android.title=String (Instagram)\n"
                    "  android.text=String (Posting to Reels...)\n"
                )
            return super().shell(command, timeout=timeout)

    class _StubIG(InstagramPoster):
        def __init__(self, *args, **kwargs) -> None:
            super().__init__(*args, **kwargs)
            self.waited = False

        def _open(self) -> None: ...
        def _handle(self) -> str:
            return "@speedig"
        def _wait_shared(self, timeout_s=None, video=None) -> None:
            self.waited = True

    ig_elements = [
        Element(text="Home", bounds=(0, 2200, 200, 2300)),
        Element(text="Your story", bounds=(100, 200, 300, 300)),
        Element(text="Share", bounds=(900, 2200, 1050, 2320), clickable=True),
    ]
    j = Journal(tmp_path / "robot.db")
    j.start_job("ig-job", "sitting")
    latch: set[str] = set()
    screen = FakeScreen(ig_elements)
    spec = PostSpec(upload_id="ig1", platform="instagram", video=Path("v.mp4"), length_s=30.0, caption="hi")
    poster = _StubIG(_ResumedIGPhone(guard=fake_guard()), screen, j, "ig-job",
                     package=INSTAGRAM, user=10, publish_latch=latch)
    res = poster.post(spec)
    assert res.outcome == UNSURE
    assert poster.waited is True
    assert INSTAGRAM in latch
    assert "Share" not in screen.taps

    # Second call in the same sitting is blocked immediately by the latch.
    screen2 = FakeScreen(ig_elements)
    poster2 = _StubIG(FakePhone(guard=fake_guard()), screen2, j, "ig-job",
                      package=INSTAGRAM, user=10, publish_latch=latch)
    res2 = poster2.post(PostSpec(upload_id="ig2", platform="instagram", video=Path("v2.mp4"), length_s=30.0, caption="x"))
    j.close()
    assert res2.outcome == UNSURE
    assert "refusing to tap Share again" in (res2.reason or "")
    assert "Share" not in screen2.taps


def test_youtube_resumed_upload_and_sitting_latch_never_tap_upload(tmp_path: Path) -> None:
    """Same double-publish protection on YouTube: a resumed Short upload stops before Create/Upload Short."""
    from robotapp.post.youtube import YOUTUBE, YouTubePoster

    notif_reads = [0]

    class _ResumedYTPhone(FakePhone):
        def shell(self, command: str, timeout: int = 60) -> str:
            if "dumpsys notification" in command:
                notif_reads[0] += 1
                if notif_reads[0] == 1:
                    return ""
                return (
                    "NotificationRecord(0x1 pkg=com.google.android.youtube user=UserHandle{10} id=7)\n"
                    "  android.title=String (Uploading 1 video)\n"
                    "  android.text=String (42% uploaded)\n"
                )
            return super().shell(command, timeout=timeout)

    class _StubYT(YouTubePoster):
        def __init__(self, *args, **kwargs) -> None:
            super().__init__(*args, **kwargs)
            self.waited = False

        def _open(self) -> None: ...
        def _check_channel(self) -> str:
            return "@speedyt"
        def _wait_uploaded(self, video=None) -> None:
            self.waited = True

    yt_elements = [
        Element(text="Home", bounds=(0, 2200, 200, 2300)),
        Element(text="Shorts", bounds=(200, 2200, 400, 2300)),
        Element(text="Upload Short", bounds=(800, 2200, 1050, 2320), clickable=True),
    ]
    j = Journal(tmp_path / "robot.db")
    j.start_job("yt-job", "sitting")
    latch: set[str] = set()
    screen = FakeScreen(yt_elements)
    spec = PostSpec(upload_id="yt1", platform="youtube", video=Path("v.mp4"), length_s=30.0, title="hi")
    poster = _StubYT(_ResumedYTPhone(guard=fake_guard()), screen, j, "yt-job",
                     package=YOUTUBE, user=10, publish_latch=latch)
    res = poster.post(spec)
    assert res.outcome == UNSURE
    assert poster.waited is True
    assert YOUTUBE in latch
    assert "Upload Short" not in screen.taps

    screen2 = FakeScreen(yt_elements)
    poster2 = _StubYT(FakePhone(guard=fake_guard()), screen2, j, "yt-job",
                      package=YOUTUBE, user=10, publish_latch=latch)
    res2 = poster2.post(PostSpec(upload_id="yt2", platform="youtube", video=Path("v2.mp4"), length_s=30.0, title="x"))
    j.close()
    assert res2.outcome == UNSURE
    assert "refusing to tap Upload again" in (res2.reason or "")
    assert "Upload Short" not in screen2.taps


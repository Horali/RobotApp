"""XML replay and self-healing tests for the TikTok poster (self-healing §5, Commit 7)."""

from pathlib import Path
from types import SimpleNamespace

import pytest

from robotapp import incidents
from robotapp.errors import NonRecoverableStop
from robotapp.fake import FakePhone, fake_guard
from robotapp.journal import Journal
from robotapp.post.base import PostSpec
from robotapp.post.tiktok import TIKTOK_US, NotPublished, TikTokPoster
from robotapp.ui import Element, load_xml_fixture

FIXTURES = Path(__file__).parent / "fixtures" / "incidents"


def _fake_clock(monkeypatch) -> None:
    """A clock that jumps on every sleep, for this poster and for `ui`'s own waits."""
    from robotapp import ui as ui_module
    from robotapp.post import tiktok as tiktok_module

    now = [0.0]

    def monotonic() -> float:
        return now[0]

    def sleep(seconds: float) -> None:
        now[0] += seconds

    clock = SimpleNamespace(monotonic=monotonic, sleep=sleep, time=monotonic)
    monkeypatch.setattr(tiktok_module, "time", clock)
    monkeypatch.setattr(ui_module, "time", clock)


def _el(text: str = "", desc: str = "", bounds=(0, 0, 100, 100), clickable: bool = False,
        enabled: bool = True) -> Element:
    return Element(text=text, desc=desc, bounds=bounds, clickable=clickable, enabled=enabled)


NAV = [
    _el(desc="Create", bounds=(480, 2200, 600, 2320), clickable=True),
    _el(desc="Profile", bounds=(900, 2200, 1080, 2320), clickable=True),
    _el(desc="Search", bounds=(700, 2200, 800, 2320), clickable=True),
]
HOME = [_el("For You", bounds=(0, 2200, 200, 2300)), _el("Following", bounds=(200, 2200, 400, 2300)), *NAV]
PROFILE = [
    _el("Edit profile", bounds=(100, 300, 400, 350)),
    _el("Followers", bounds=(100, 400, 300, 450)),
    _el("@g2gchannel", bounds=(100, 500, 400, 550)),
    _el("", desc="video tile", bounds=(370, 900, 730, 1400), clickable=True),
    *NAV,
]
VIDEO = [
    _el(desc="Share", bounds=(900, 1200, 1050, 1300), clickable=True),
    _el(desc="Like", bounds=(900, 1000, 1050, 1100), clickable=True),
]
SHARE_SHEET = [
    _el("Copy link", bounds=(100, 1800, 900, 1900), clickable=True),
    _el("Save video", bounds=(100, 1900, 900, 2000), clickable=True),
]
CAMERA = [
    _el("Upload", bounds=(900, 2100, 1050, 2200), clickable=True),
    _el("Record", bounds=(480, 2100, 600, 2200)),
]
GALLERY = [
    _el("Videos", bounds=(0, 200, 200, 300), clickable=True),
    _el("0:41", bounds=(100, 400, 200, 450)),
    _el("", desc="video thumbnail", bounds=(0, 500, 540, 900), clickable=True),
]
EDITOR = [_el("Next", bounds=(900, 2200, 1050, 2320), clickable=True), _el("Add sound", bounds=(100, 2100, 300, 2200))]
POST = [
    _el("Add description", bounds=(100, 1800, 900, 1900), clickable=True),
    _el("Everyone can view", bounds=(100, 1700, 500, 1750)),
    _el("Post", bounds=(900, 2200, 1050, 2320), clickable=True),
]


class ReplayScreen:
    """A scripted screen whose states are element lists; one state can be a saved XML dump."""

    def __init__(self, states: dict[str, list[Element]], state: str = "home") -> None:
        self.states = states
        self.state = state
        self.taps: list[str] = []
        self.typed: list[str] = []
        self._clipboard = "https://www.tiktok.com/@g2gchannel/video/7300000000000000001"

    def elements(self) -> list[Element]:
        return list(self.states[self.state])

    def tap(self, element: Element) -> None:
        label = (element.text or element.desc or "").strip()
        self.taps.append(label or "row")
        moves = {
            ("home", "Profile"): "profile",
            ("profile", "Profile"): "profile",
            ("home", "Create"): "camera",
            ("profile", "Create"): "camera",
            ("camera", "Upload"): "gallery",
            ("gallery", "video thumbnail"): "editor",
            ("editor", "Next"): "post",
            ("post", "Post"): "home",
            ("profile", "video tile"): "video",
            ("video", "Share"): "share_sheet",
        }
        target = moves.get((self.state, label))
        if target:
            self.state = target

    def tap_point(self, x: int, y: int) -> None:
        self.taps.append(f"point:{x},{y}")
        if self.state == "profile":
            self.state = "video"

    def press_back(self) -> None:
        self.taps.append("back")
        if self.state == "video":
            self.state = "home"

    def type_text(self, text: str, min_ms: int = 40, max_ms: int = 110, index: int = 0) -> None:
        self.typed.append(text)

    def type_secret(self, secret, index: int = 1) -> None:
        self.typed.append("<secret>")

    def set_text(self, text: str) -> None:
        self.typed.append(text)

    def clear_field(self) -> None:
        self.typed.clear()

    def swipe_up(self) -> None:
        pass

    def hide_keyboard(self) -> None:
        self.taps.append("hide_keyboard")

    def long_press(self, element: Element) -> None:
        pass

    def drag(self, x1: int, y1: int, x2: int, y2: int, steps: int = 20) -> None:
        pass

    def screenshot(self, path: Path) -> None:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        Path(path).write_bytes(b"\x89PNG fake")

    def size(self) -> tuple[int, int]:
        return 1080, 2400

    def clipboard(self) -> str | None:
        # Empty until "Copy link" is tapped, like a real phone: the poster reads it BEFORE the tap too and
        # must not record a link that was already there (risk 3, 2026-12-12 review).
        return self._clipboard if "Copy link" in self.taps else None

    def focused_text(self) -> str | None:
        return self.typed[-1] if self.typed else None

    def dump_xml(self) -> str:
        """The state as a hierarchy dump, so an incident bundle gets a real `hierarchy.xml`."""
        import xml.etree.ElementTree as ET

        root = ET.Element("hierarchy", rotation="0")
        for e in self.states[self.state]:
            ET.SubElement(root, "node", {
                "text": e.text or "", "content-desc": e.desc or "", "resource-id": e.resource_id or "",
                "bounds": f"[{e.bounds[0]},{e.bounds[1]}][{e.bounds[2]},{e.bounds[3]}]",
                "enabled": "true" if e.enabled else "false",
                "clickable": "true" if e.clickable else "false",
            })
        return ET.tostring(root, encoding="unicode")


class LinkedPhone(FakePhone):
    def __init__(self, screen: ReplayScreen) -> None:
        super().__init__(guard=fake_guard())
        self.screen = screen

    def tap(self, x: int, y: int) -> None:
        super().tap(x, y)
        self.screen.tap_point(x, y)


@pytest.fixture(autouse=True)
def short_video_page_wait(monkeypatch):
    monkeypatch.setattr(TikTokPoster, "VIDEO_PAGE_WAIT_S", 0.05)


@pytest.fixture()
def journal(tmp_path):
    j = Journal(tmp_path / "robot.db")
    j.start_job("job-1", "post")
    yield j
    j.close()


def spec(upload_id: str = "u1") -> PostSpec:
    return PostSpec(upload_id=upload_id, platform="tiktok", video=Path("x.mp4"), length_s=41.0,
                    caption="nice one", hashtags=["#g2g"])


def _states(**extra: list[Element]) -> dict[str, list[Element]]:
    states = {
        "home": HOME, "profile": PROFILE, "video": VIDEO, "share_sheet": SHARE_SHEET,
        "camera": CAMERA, "gallery": GALLERY, "editor": EDITOR, "post": POST,
    }
    states.update(extra)
    return states


def _poster(screen: ReplayScreen, journal: Journal, tmp_path, job_id: str = "job-1",
            phone: FakePhone | None = None) -> TikTokPoster:
    return TikTokPoster(phone or LinkedPhone(screen), screen, journal, job_id,
                        package=TIKTOK_US, user=10, incidents_dir=tmp_path / "incidents")


def _bundles(tmp_path) -> list[dict]:
    return incidents.load_incidents(tmp_path / "incidents")


def test_the_continue_editing_fixture_taps_save_draft_and_never_discards(journal, monkeypatch, tmp_path) -> None:
    """Continue editing this post? taps Save draft, never Discard, and reaches the post screen."""
    _fake_clock(monkeypatch)
    continue_editing = load_xml_fixture(FIXTURES / "2026-12-04-tiktok-continue-editing.xml")

    class DraftScreen(ReplayScreen):
        def __init__(self) -> None:
            super().__init__(_states(continue_editing=continue_editing), state="home")
            self.draft_pending = True

        def tap(self, element: Element) -> None:
            label = (element.text or element.desc or "").strip()
            if self.state == "home" and label == "Profile" and self.draft_pending:
                self.draft_pending = False
                self.taps.append(label)
                self.state = "continue_editing"
                return
            if self.state == "continue_editing" and label == "Save draft":
                self.taps.append(label)
                self.state = "profile"
                return
            super().tap(element)

    screen = DraftScreen()
    result = _poster(screen, journal, tmp_path).post(spec(), dry_run=True)

    assert result.outcome == "dry_run"
    assert "Save draft" in screen.taps
    assert "Discard" not in screen.taps
    assert "Post" not in screen.taps


def test_the_play_additional_files_fixture_dismisses_and_uses_leave_play(journal, monkeypatch, tmp_path) -> None:
    """Play's additional-files sheet dismisses via Dismiss update dialog and uses leave_play (no TikTok force-stop)."""
    _fake_clock(monkeypatch)
    play_sheet = load_xml_fixture(FIXTURES / "2026-12-04-tiktok-play-additional-files.xml")

    class PlayScreen(ReplayScreen):
        def __init__(self) -> None:
            super().__init__(_states(play_sheet=play_sheet), state="home")
            self.play_pending = True
            self.profile_reads = 0

        def elements(self) -> list[Element]:
            if self.state == "profile" and self.play_pending:
                self.profile_reads += 1
                if self.profile_reads >= 2:
                    self.play_pending = False
                    self.state = "play_sheet"
                    phone._fore = "com.android.vending"
            return super().elements()

        def tap(self, element: Element) -> None:
            label = (element.text or element.desc or "").strip()
            if self.state == "play_sheet" and label == "Dismiss update dialog":
                self.taps.append(label)
                return
            super().tap(element)

        def press_back(self) -> None:
            self.taps.append("back")
            if self.state == "play_sheet":
                phone._fore = TIKTOK_US
                self.state = "home"
                return
            super().press_back()

    screen = PlayScreen()
    phone = LinkedPhone(screen)
    phone._fore = TIKTOK_US
    poster = _poster(screen, journal, tmp_path, phone=phone)
    leave_calls: list[int] = []
    orig_leave = poster._leave_play

    def tracked_leave() -> bool:
        leave_calls.append(1)
        return orig_leave()

    poster._leave_play = tracked_leave
    result = poster.post(spec(), dry_run=True)

    assert result.outcome == "dry_run"
    assert "Dismiss update dialog" in screen.taps
    assert leave_calls == [1]
    assert sum(1 for c in phone.commands if "force-stop" in c and TIKTOK_US in c) == 1
    assert "Post" not in screen.taps


def test_the_add_to_desktop_fixture_after_post_clears_without_restart_or_second_press(
    journal, monkeypatch, tmp_path
) -> None:
    """Add TikTok to desktop? after Post clears with Not now during post_press without restarting or pressing twice."""
    _fake_clock(monkeypatch)
    monkeypatch.setattr("robotapp.post.tiktok.engage", lambda phone: 0.0)
    add_desktop = load_xml_fixture(FIXTURES / "2026-12-04-tiktok-add-to-desktop.xml")
    restarts: list[int] = []

    class DesktopScreen(ReplayScreen):
        def __init__(self) -> None:
            super().__init__(_states(add_desktop=add_desktop), state="home")
            self.popup_pending = True

        def tap(self, element: Element) -> None:
            label = (element.text or element.desc or "").strip()
            if self.state == "post" and label == "Post" and self.popup_pending:
                self.popup_pending = False
                self.taps.append(label)
                self.state = "add_desktop"
                return
            if self.state == "add_desktop" and label == "Not now":
                self.taps.append(label)
                self.state = "home"
                return
            super().tap(element)

    screen = DesktopScreen()
    poster = _poster(screen, journal, tmp_path)
    poster._restart_from_open = lambda: restarts.append(1)
    result = poster.post(spec())

    assert restarts == []
    assert result.outcome == "posted"
    assert result.url == "https://www.tiktok.com/@g2gchannel/video/7300000000000000001"
    assert "Not now" in screen.taps
    assert "Add" not in screen.taps
    assert screen.taps.count("Post") == 1
    assert journal.pressed("job-1", "u1") is True


def test_the_captcha_fixture_stops_the_brand_with_a_bundle(journal, monkeypatch, tmp_path) -> None:
    """Guard 0: a CAPTCHA stops the brand immediately with zero taps and saves an incident bundle."""
    _fake_clock(monkeypatch)
    captcha = load_xml_fixture(FIXTURES / "2026-12-04-tiktok-captcha.xml")
    screen = ReplayScreen(_states(captcha=captcha), state="captcha")

    with pytest.raises(NonRecoverableStop) as caught:
        _poster(screen, journal, tmp_path).post(spec())

    assert caught.value.scope == "brand"
    assert caught.value.kind == "captcha"
    assert journal.pressed("job-1", "u1") is False
    assert screen.taps == []
    bundles = _bundles(tmp_path)
    assert bundles, "a stop must leave an incident bundle"
    folder = Path(bundles[0]["dir"])
    assert (folder / "incident.json").exists()
    assert (folder / "screenshot.png").exists()
    assert (folder / "hierarchy.xml").read_text(encoding="utf-8").strip()


@pytest.mark.parametrize("mode", ["missing", "disabled"])
def test_a_missing_or_disabled_post_button_fails_before_the_press(journal, monkeypatch, tmp_path, mode) -> None:
    """Rule 2 of §4: the Post button must be visible and enabled before claiming the journal."""
    _fake_clock(monkeypatch)
    if mode == "missing":
        post_els = [e for e in POST if (e.text or e.desc).strip() != "Post"]
    else:
        post_els = [
            _el("Add description", bounds=(100, 1800, 900, 1900), clickable=True),
            _el("Everyone can view", bounds=(100, 1700, 500, 1750)),
            _el("Post", bounds=(900, 2200, 1050, 2320), clickable=True, enabled=False),
        ]
    screen = ReplayScreen(_states(post=post_els))

    result = _poster(screen, journal, tmp_path).post(spec())

    assert result.outcome == "failed_before_post"
    assert "Post" in (result.reason or "")
    assert journal.pressed("job-1", "u1") is False
    assert "Post" not in screen.taps


def test_a_failed_post_tap_is_recorded_unsure_and_never_repeated(journal, monkeypatch, tmp_path) -> None:
    """A Post tap that raises after claim is UNSURE with a bundle, and a second post never taps Post again."""
    _fake_clock(monkeypatch)
    monkeypatch.setattr("robotapp.post.tiktok.engage", lambda phone: 0.0)

    class TapRaises(ReplayScreen):
        def tap(self, element: Element) -> None:
            if (element.text or element.desc).strip() == "Post" and self.state == "post":
                self.taps.append("Post")
                raise TimeoutError("the tap landed, the answer did not")
            super().tap(element)

    screen = TapRaises(_states())
    first = _poster(screen, journal, tmp_path).post(spec())

    assert first.outcome == "unsure_after_post"
    assert screen.taps.count("Post") == 1
    assert journal.pressed("job-1", "u1") is True
    assert [b["result"] for b in _bundles(tmp_path)] == ["unsure_after_post"]

    again = _poster(screen, journal, tmp_path).post(spec())
    assert again.outcome == "failed_before_post"
    assert screen.taps.count("Post") == 1


def test_an_already_claimed_upload_never_presses_post_again(journal, monkeypatch, tmp_path) -> None:
    """Both the same job and a later job refuse to press Post when the journal holds the claim."""
    _fake_clock(monkeypatch)
    monkeypatch.setattr("robotapp.post.tiktok.engage", lambda phone: 0.0)
    journal.claim_press("job-1", "u1", "tiktok")

    same_job = _poster(ReplayScreen(_states()), journal, tmp_path, job_id="job-1").post(spec())
    assert same_job.outcome == "unsure_after_post"
    assert "already pressed" in (same_job.reason or "")

    journal.start_job("job-2", "post")
    screen2 = ReplayScreen(_states())
    next_job = _poster(screen2, journal, tmp_path, job_id="job-2").post(spec())
    assert next_job.outcome == "unsure_after_post"
    assert "job-1" in (next_job.reason or "")
    assert "Post" not in screen2.taps


def test_not_published_escapes_step_runner_and_reports_unsure(journal, monkeypatch, tmp_path) -> None:
    """NotPublished subclasses AbortPost so StepRunner re-raises it untouched and post() says published nothing."""
    _fake_clock(monkeypatch)
    no_videos_profile = [e for e in PROFILE if (e.desc or "") != "video tile"]
    screen = ReplayScreen(_states(profile=no_videos_profile))

    def fail_tap_point(x: int, y: int) -> None:
        screen.taps.append(f"point:{x},{y}")

    screen.tap_point = fail_tap_point
    assert issubclass(NotPublished, RuntimeError)

    result = _poster(screen, journal, tmp_path).post(spec())

    assert result.outcome == "unsure_after_post"
    assert "published nothing" in (result.reason or "")
    assert screen.taps.count("Post") == 1
    assert journal.pressed("job-1", "u1") is True


def test_gallery_multi_video_fixture_picks_matching_duration_and_taps_next(journal, monkeypatch, tmp_path) -> None:
    """2026-12-04: Recents showed 00:42 before 00:51 in Select-multiple mode; pick tile 1 and tap Next."""
    _fake_clock(monkeypatch)
    gallery_multi = load_xml_fixture(FIXTURES / "2026-12-04-tiktok-gallery-multi-video.xml")

    class MultiGalleryScreen(ReplayScreen):
        def __init__(self) -> None:
            super().__init__(_states(gallery=gallery_multi), state="home")
            self.picked_tile = ""

        def tap(self, element: Element) -> None:
            label = (element.text or element.desc or "").strip()
            if self.state == "gallery" and label in ("tile 0", "tile 1", "tile 2"):
                self.taps.append(label)
                self.picked_tile = label
                return
            if self.state == "gallery" and label == "Next":
                self.taps.append("gallery_Next")
                if self.picked_tile:
                    self.state = "editor"
                return
            super().tap(element)

    screen = MultiGalleryScreen()
    result = _poster(screen, journal, tmp_path).post(
        PostSpec(upload_id="u1", platform="tiktok", video=Path("x.mp4"), length_s=50.8, caption="nice one"),
        dry_run=True,
    )

    assert result.outcome == "dry_run"
    assert "tile 1" in screen.taps
    assert "tile 0" not in screen.taps
    assert "gallery_Next" in screen.taps
    assert "Post" not in screen.taps


def test_wait_uploaded_ignores_other_apps_systemui_notification(journal, monkeypatch, tmp_path) -> None:
    """2026-12-05: SystemUI 'YouTube notification: Uploading 1 video' on For You must not stall TikTok."""
    _fake_clock(monkeypatch)
    monkeypatch.setattr("robotapp.post.tiktok.engage", lambda phone: 0.0)

    class CrossAppNotifyScreen(ReplayScreen):
        def elements(self) -> list[Element]:
            base = super().elements()
            if self.state == "home":
                return base + [
                    Element(desc="YouTube notification: Uploading 1 video", resource_id="com.android.systemui:id/icon")
                ]
            return base

    screen = CrossAppNotifyScreen(_states(), state="home")
    poster = _poster(screen, journal, tmp_path)
    poster._wait_uploaded()
    assert screen.state == "home"


def test_editor_signature_rejects_camera_and_gallery_over_camera_xml_fixtures() -> None:
    """2026-12-07 12:08/12:09 real Space 12 incidents: Camera ('Add sound') and Gallery ('Next') are not Editor."""
    from robotapp.post.tiktok import EDITOR as TT_EDITOR

    cam = load_xml_fixture(FIXTURES / "2026-12-07-tiktok-camera-not-editor.xml")
    gal = load_xml_fixture(FIXTURES / "2026-12-07-tiktok-gallery-over-camera.xml")
    assert TT_EDITOR.matches(cam) is False
    assert TT_EDITOR.matches(gal) is False


def test_pick_video_retaps_tile_when_gallery_next_stays_unclickable(journal, monkeypatch, tmp_path) -> None:
    """2026-12-07 12:08 real Space 12 incident: Play sheet ate first tile tap; Next stayed clickable=false."""
    _fake_clock(monkeypatch)
    gal_unselected = load_xml_fixture(FIXTURES / "2026-12-07-tiktok-gallery-over-camera.xml")
    editor = [
        _el("Next", bounds=(743, 2184, 852, 2244), clickable=True),
        _el("Add sound", bounds=(433, 222, 718, 354)),
        _el("Edit", bounds=(912, 411, 1080, 567), clickable=True),
    ]

    class _GalleryRecoveryScreen(ReplayScreen):
        def __init__(self) -> None:
            super().__init__({"gallery": gal_unselected, "editor": editor}, state="gallery")
            self.tile_taps = 0

        def tap(self, element: Element) -> None:
            self.taps.append(element.text or element.desc or f"{element.bounds}")
            if self.state == "gallery" and element.bounds[1] >= 390 and element.bounds[3] <= 1850:
                self.tile_taps += 1
                if self.tile_taps >= 2:
                    self.state = "editor"

    screen = _GalleryRecoveryScreen()
    poster = _poster(screen, journal, tmp_path)
    poster._pick_video(PostSpec(upload_id="u1", platform="tiktok", video=Path("x.mp4"), length_s=64.0))
    assert screen.tile_taps == 2
    assert screen.state == "editor"


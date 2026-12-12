"""XML replay tests for the YouTube poster (self-healing §5): a saved hierarchy dump, replayed.

Each fixture is a screen an incident bundle would hold. The test feeds it to the poster through a
scripted screen, so the recovery path is checked without a phone. The clock is faked, so a step that
would wait 30 s runs at once.
"""

from pathlib import Path
from types import SimpleNamespace

import pytest

from robotapp import incidents
from robotapp.errors import NonRecoverableStop
from robotapp.fake import FakePhone, fake_guard
from robotapp.journal import Journal
from robotapp.post.base import PostSpec
from robotapp.post.youtube import YouTubePoster
from robotapp.ui import Element, load_xml_fixture

FIXTURES = Path(__file__).parent / "fixtures" / "incidents"


def _fake_clock(monkeypatch) -> None:
    """A clock that jumps on every sleep, for this poster and for `ui`'s own waits."""
    from robotapp import ui as ui_module
    from robotapp.post import youtube as youtube_module

    now = [0.0]

    def monotonic() -> float:
        return now[0]

    def sleep(seconds: float) -> None:
        now[0] += seconds

    clock = SimpleNamespace(monotonic=monotonic, sleep=sleep)
    monkeypatch.setattr(youtube_module, "time", clock)
    monkeypatch.setattr(ui_module, "time", clock)


def _el(text: str = "", desc: str = "", bounds=(0, 0, 100, 100), clickable: bool = False) -> Element:
    return Element(text=text, desc=desc, bounds=bounds, clickable=clickable)


NAV = [
    _el("Home", desc="Home", bounds=(0, 2316, 270, 2460), clickable=True),
    _el("Shorts", desc="Shorts", bounds=(270, 2316, 540, 2460), clickable=True),
    _el("", desc="Create", bounds=(540, 2316, 810, 2460), clickable=True),
    _el("You", desc="You", bounds=(810, 2316, 1080, 2460), clickable=True),
]
HOME = [_el("Home", bounds=(48, 292, 192, 357)), _el("Shorts", bounds=(270, 292, 540, 357)), *NAV]
YOU = [_el("View channel", bounds=(24, 300, 500, 360)), _el("Horali Cript", bounds=(24, 360, 500, 420)), *NAV]
CAMERA = [
    _el("", desc="Import video from photo library", bounds=(0, 1662, 216, 1926), clickable=True),
    _el("", desc="Close camera", bounds=(0, 60, 120, 180), clickable=True),
]
PICKER = [
    _el("Close", bounds=(0, 60, 120, 180), clickable=True),
    _el("Create from gallery", bounds=(300, 200, 700, 300)),
    _el("Recents", bounds=(700, 200, 900, 300), clickable=True),
    _el("0:48", bounds=(10, 600, 120, 640)),
    _el("", desc="", bounds=(3, 641, 357, 1270), clickable=True),
    _el("Next", bounds=(552, 2272, 1032, 2419), clickable=True),
]
EDITOR = [
    _el("Swipe up to edit", bounds=(0, 300, 1080, 400)),
    _el("Exit editor", bounds=(0, 60, 200, 180), clickable=True),
    _el("Next", bounds=(558, 2310, 1032, 2430), clickable=True),
]
DETAILS = [
    _el("", desc="Navigate up", bounds=(24, 120, 120, 220), clickable=True),
    _el("Add details", bounds=(216, 139, 520, 220), clickable=True),
    _el("Caption your Short", bounds=(300, 260, 780, 320), clickable=True),
    _el("Save draft", bounds=(36, 2170, 520, 2290), clickable=True),
    _el("Upload Short", bounds=(540, 2170, 1044, 2290), clickable=True),
]
UPLOADED = [_el("Upload complete"), *NAV]
CHANNEL = [
    _el("Search", desc="Search", bounds=(792, 108, 936, 252), clickable=True),
    _el("Drafts", bounds=(0, 852, 358, 1449), clickable=True),
    _el("Big win #shorts", desc="Big win #shorts", bounds=(361, 852, 719, 1449), clickable=True),
    _el("More actions", desc="More actions", bounds=(653, 876, 707, 930), clickable=True),
]
VIDEO_MENU = [_el("Promote"), _el("Share", clickable=True), _el("Delete")]
SHARE_SHEET = [_el("Copy link", bounds=(60, 1908, 1056, 2052), clickable=True)]


class ReplayScreen:
    """A scripted screen whose states are element lists; one state can be a saved XML dump."""

    def __init__(self, states: dict[str, list[Element]], state: str = "home") -> None:
        self.states = states
        self.state = state
        self.taps: list[str] = []
        self.backs = 0
        self.typed: list[str] = []
        self._clipboard = "https://youtube.com/shorts/replay1"

    def elements(self) -> list[Element]:
        return list(self.states[self.state])

    def tap(self, element: Element) -> None:
        label = (element.text or element.desc or "").strip()
        self.taps.append(label or "row")
        moves = {
            ("home", "You"): "you",
            ("you", "Home"): "home",
            ("home", "Create"): "camera",
            ("camera", "Import video from photo library"): "picker",
            ("picker", "Next"): "editor",
            ("editor", "Next"): "details",
            ("details", "Upload Short"): "uploaded",
            ("uploaded", "You"): "you",
            ("you", "View channel"): "channel",
            ("channel", "More actions"): "video_menu",
            ("video_menu", "Share"): "share_sheet",
            ("share_sheet", "Copy link"): "channel",
        }
        target = moves.get((self.state, label))
        if target:
            self.state = target

    def press_back(self) -> None:
        self.backs += 1
        if self.state in ("draft_picker", "promo"):
            self.state = "camera" if self.state == "draft_picker" else "details"

    def type_text(self, text: str, min_ms: int = 40, max_ms: int = 110, index: int = 0) -> None:
        self.typed.append(text)

    def type_secret(self, secret, index: int = 1) -> None:
        self.typed.append("<secret>")

    def set_text(self, text: str) -> None:
        self.typed.append(text)

    def clear_field(self) -> None:
        self.typed.append("")

    def swipe_up(self) -> None:
        pass

    def hide_keyboard(self) -> None:
        pass

    def long_press(self, element: Element) -> None:
        pass

    def drag(self, x1: int, y1: int, x2: int, y2: int, steps: int = 20) -> None:
        pass

    def screenshot(self, path: Path) -> None:
        Path(path).write_bytes(b"")

    def size(self) -> tuple[int, int]:
        return 1080, 2460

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
        self.screen.tap(_el(bounds=(x, y, x + 1, y + 1)))


@pytest.fixture()
def journal(tmp_path):
    j = Journal(tmp_path / "robot.db")
    j.start_job("job-1", "post")
    yield j
    j.close()


def spec(upload_id: str = "u1") -> PostSpec:
    return PostSpec(upload_id=upload_id, platform="youtube", video=Path("x.mp4"), length_s=48.0,
                    title="Big win #shorts", caption="Big win #shorts", hashtags=["#shorts"])


def _states(**extra: list[Element]) -> dict[str, list[Element]]:
    states = {"home": HOME, "you": YOU, "camera": CAMERA, "picker": PICKER, "editor": EDITOR,
              "details": DETAILS, "uploaded": UPLOADED, "channel": CHANNEL, "video_menu": VIDEO_MENU,
              "share_sheet": SHARE_SHEET}
    states.update(extra)
    return states


def _poster(screen: ReplayScreen, journal: Journal, tmp_path, job_id: str = "job-1") -> YouTubePoster:
    return YouTubePoster(LinkedPhone(screen), screen, journal, job_id, incidents_dir=tmp_path / "incidents")


def _bundles(tmp_path) -> list[dict]:
    return incidents.load_incidents(tmp_path / "incidents")


def test_the_draft_picker_fixture_is_closed_and_the_post_continues(journal, monkeypatch, tmp_path) -> None:
    """A draft picker left by an interrupted run: its Close is tapped, and the dry run still reaches details."""
    _fake_clock(monkeypatch)
    monkeypatch.setattr("robotapp.post.youtube.engage", lambda phone: 0.0)
    picker = load_xml_fixture(FIXTURES / "2026-12-04-youtube-draft-picker.xml")

    class DraftScreen(ReplayScreen):
        def tap(self, element: Element) -> None:
            label = (element.text or element.desc or "").strip()
            if self.state == "home" and label == "Create":
                self.taps.append(label)
                self.state = "draft_picker"
                return
            if self.state == "draft_picker" and label == "Close draft picker":
                self.taps.append(label)
                self.state = "camera"
                return
            super().tap(element)

    screen = DraftScreen(_states(draft_picker=picker), state="home")
    result = _poster(screen, journal, tmp_path).post(spec(), dry_run=True)

    assert result.outcome == "dry_run"
    assert screen.state == "details"
    assert "Close draft picker" in screen.taps
    assert "Start over" not in screen.taps          # never start over: it throws the draft away
    assert "Upload Short" not in screen.taps


def test_the_promo_overlay_is_dismissed_with_not_now(journal, monkeypatch, tmp_path) -> None:
    """A promo over the Shorts camera: only "Not now" is tapped; Save draft and Upload Short are not."""
    _fake_clock(monkeypatch)
    monkeypatch.setattr("robotapp.post.youtube.engage", lambda phone: 0.0)
    promo = load_xml_fixture(FIXTURES / "2026-12-04-youtube-promo-overlay.xml")

    class PromoScreen(ReplayScreen):
        """The camera opens, then a promo lands over it before the gallery is picked."""

        def __init__(self) -> None:
            super().__init__(_states(promo=promo), state="home")
            self.camera_reads = 0
            self.promo_shown = False

        def tap(self, element: Element) -> None:
            label = (element.text or element.desc or "").strip()
            if self.state == "promo":
                self.taps.append(label)
                if label == "Not now":
                    self.state = "camera"
                return
            super().tap(element)

        def elements(self) -> list[Element]:
            if self.state == "camera" and not self.promo_shown:
                self.camera_reads += 1
                if self.camera_reads >= 2:
                    self.promo_shown = True
                    self.state = "promo"
            return super().elements()

    screen = PromoScreen()
    result = _poster(screen, journal, tmp_path).post(spec(), dry_run=True)

    assert result.outcome == "dry_run"
    assert "Not now" in screen.taps
    assert "Save draft" not in screen.taps
    assert "Upload Short" not in screen.taps
    assert "Get Premium" not in screen.taps


def test_the_signed_out_fixture_stops_the_brand_with_a_bundle(journal, monkeypatch, tmp_path) -> None:
    """Guard 0: a logged-out account is not something recovery may touch. Stop, and save the screen."""
    _fake_clock(monkeypatch)
    signed_out = load_xml_fixture(FIXTURES / "2026-12-04-youtube-signed-out.xml")
    screen = ReplayScreen(_states(signed_out=signed_out), state="signed_out")

    with pytest.raises(NonRecoverableStop) as caught:
        _poster(screen, journal, tmp_path).post(spec())

    assert caught.value.scope == "brand"
    assert caught.value.kind == "logged_out"
    assert journal.pressed("job-1", "u1") is False
    assert screen.taps == []                       # nothing was pressed on a login wall
    bundles = _bundles(tmp_path)
    assert bundles, "a stop must leave an incident bundle"
    folder = Path(bundles[0]["dir"])
    assert (folder / "incident.json").exists()
    assert (folder / "screenshot.png").exists()
    assert (folder / "hierarchy.xml").read_text(encoding="utf-8").strip()


def test_a_failed_upload_tap_is_recorded_unsure_and_never_repeated(journal, monkeypatch, tmp_path) -> None:
    """The tap raises after the claim: UNSURE with a bundle, and a second post never taps Upload again."""
    _fake_clock(monkeypatch)
    monkeypatch.setattr("robotapp.post.youtube.engage", lambda phone: 0.0)
    monkeypatch.setattr(YouTubePoster, "UPLOAD_START_GRACE_S", 0.1)

    class TapRaises(ReplayScreen):
        def tap(self, element: Element) -> None:
            if (element.text or element.desc).strip() == "Upload Short" and self.state == "details":
                self.taps.append("Upload Short")
                raise TimeoutError("the tap landed, the answer did not")
            super().tap(element)

    screen = TapRaises(_states())
    first = _poster(screen, journal, tmp_path).post(spec())

    assert first.outcome == "unsure_after_post"
    assert screen.taps.count("Upload Short") == 1
    assert journal.pressed("job-1", "u1") is True
    assert [b["result"] for b in _bundles(tmp_path)] == ["unsure_after_post"]

    again = _poster(screen, journal, tmp_path).post(spec())
    # The app is on the "uploaded" screen, not on Home: the second post fails before any press.
    assert again.outcome == "failed_before_post"
    assert screen.taps.count("Upload Short") == 1


def test_a_second_post_of_the_same_upload_never_presses_upload_again(journal, monkeypatch, tmp_path) -> None:
    """The journal already holds the press: the poster must refuse before any screen work."""
    _fake_clock(monkeypatch)
    monkeypatch.setattr("robotapp.post.youtube.engage", lambda phone: 0.0)
    journal.claim_press("job-1", "u1", "youtube")
    screen = ReplayScreen(_states())

    result = _poster(screen, journal, tmp_path).post(spec())

    assert result.outcome == "unsure_after_post"
    assert "already pressed" in (result.reason or "")
    assert "Upload Short" not in screen.taps


def test_a_missing_upload_button_fails_before_the_press(journal, monkeypatch, tmp_path) -> None:
    """Rule 2 of §4: the button must be found and enabled before the journal is claimed."""
    _fake_clock(monkeypatch)
    no_upload = [e for e in DETAILS if (e.text or e.desc).strip() != "Upload Short"]
    screen = ReplayScreen(_states(details=no_upload))

    result = _poster(screen, journal, tmp_path).post(spec())

    assert result.outcome == "failed_before_post"
    assert "Upload Short" in (result.reason or "")
    assert journal.pressed("job-1", "u1") is False
    assert "Upload Short" not in screen.taps


def test_a_popup_after_the_press_is_cleared_without_a_restart_or_a_second_press(journal, monkeypatch, tmp_path) -> None:
    """A post_press step may recover the screen, but never restarts the app or presses Upload again."""
    _fake_clock(monkeypatch)
    monkeypatch.setattr("robotapp.post.youtube.engage", lambda phone: 0.0)
    restarts: list[int] = []

    class StuckAfterUpload(ReplayScreen):
        def __init__(self) -> None:
            super().__init__(_states(), state="home")
            self.stuck = False

        def tap(self, element: Element) -> None:
            super().tap(element)
            if self.state == "uploaded" and not self.stuck:
                self.stuck = True
                self.state = "promo_after"      # a promo lands before the feed is back

        def press_back(self) -> None:
            super().press_back()
            if self.state == "promo_after":
                self.state = "uploaded"

    promo = load_xml_fixture(FIXTURES / "2026-12-04-youtube-promo-overlay.xml")
    screen = StuckAfterUpload()
    screen.states["promo_after"] = promo
    poster = _poster(screen, journal, tmp_path)
    poster._restart_from_open = lambda: restarts.append(1)

    result = poster.post(spec())

    assert restarts == []                          # never a restart after the press
    assert screen.taps.count("Upload Short") == 1
    assert journal.pressed("job-1", "u1") is True
    assert result.outcome in ("posted", "unsure_after_post")


def test_next_to_details_repicks_video_when_gallery_next_is_disabled(journal, monkeypatch, tmp_path) -> None:
    """2026-12-07 12:37 real Space 12 incident: gallery Next stayed enabled=false after missed tile tap."""
    _fake_clock(monkeypatch)
    gal_disabled = load_xml_fixture(FIXTURES / "2026-12-07-youtube-gallery-disabled-next.xml")
    states = _states()
    states["picker_disabled"] = gal_disabled

    class _RepickScreen(ReplayScreen):
        def __init__(self) -> None:
            super().__init__(states, state="picker_disabled")
            self.video_taps = 0

        def tap(self, element: Element) -> None:
            label = (element.text or element.desc or "").strip()
            self.taps.append(label)
            if self.state == "picker_disabled" and label.endswith(".mp4"):
                self.video_taps += 1
                self.state = "editor"
            elif self.state == "editor" and label == "Next":
                self.state = "details"

    screen = _RepickScreen()
    poster = _poster(screen, journal, tmp_path)
    poster._next_to_details(PostSpec(upload_id="u1", platform="youtube", video=Path("x.mp4"), length_s=64.0))
    assert screen.video_taps == 1
    assert screen.state == "details"


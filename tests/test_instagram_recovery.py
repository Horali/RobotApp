"""XML replay and self-healing tests for the Instagram poster (self-healing §5, Commit 6)."""

from pathlib import Path
from types import SimpleNamespace

import pytest

from robotapp import incidents
from robotapp.errors import NonRecoverableStop
from robotapp.fake import FakePhone, fake_guard
from robotapp.journal import Journal
from robotapp.post.base import PostSpec
from robotapp.post.instagram import InstagramPoster
from robotapp.ui import Element, load_xml_fixture

FIXTURES = Path(__file__).parent / "fixtures" / "incidents"


def _fake_clock(monkeypatch) -> None:
    """A clock that jumps on every sleep, for this poster and for `ui`'s own waits."""
    from robotapp import ui as ui_module
    from robotapp.post import instagram as ig_module

    now = [0.0]

    def monotonic() -> float:
        return now[0]

    def sleep(seconds: float) -> None:
        now[0] += seconds

    clock = SimpleNamespace(monotonic=monotonic, sleep=sleep, time=monotonic)
    monkeypatch.setattr(ig_module, "time", clock)
    monkeypatch.setattr(ui_module, "time", clock)


def _el(text: str = "", desc: str = "", bounds=(0, 0, 100, 100), clickable: bool = False,
        enabled: bool = True) -> Element:
    return Element(text=text, desc=desc, bounds=bounds, clickable=clickable, enabled=enabled)


NAV = [
    _el(desc="Home", bounds=(0, 2193, 216, 2340), clickable=True),
    _el(desc="Search", bounds=(216, 2193, 432, 2340), clickable=True),
    _el(desc="Create", bounds=(432, 2193, 648, 2340), clickable=True),
    _el(desc="Profile", bounds=(864, 2193, 1080, 2340), clickable=True),
]
HOME = [_el("For you"), _el("Following"), *NAV]
PROFILE = [_el("Edit profile"), _el("Followers"), _el("@g2g.clips"), _el("Reels", bounds=(100, 1200, 300, 1300)), *NAV]
NEW_POST = [
    _el("Cancel", bounds=(20, 60, 140, 200), clickable=True),
    _el("New post", bounds=(300, 60, 700, 200)),
    _el("Next", bounds=(900, 60, 1050, 200), clickable=True),
    _el("Recents", bounds=(40, 1300, 300, 1400), clickable=True),
    _el("Select", bounds=(40, 600, 300, 700), clickable=True),
    _el("1:02", bounds=(40, 2100, 200, 2160)),
    _el("", desc="Selected Video thumbnail created on December 4, 2026 6:01 AM",
        bounds=(0, 1450, 353, 1750), clickable=True),
]
EDITOR = [_el("Next", bounds=(900, 2200, 1050, 2320), clickable=True), _el("Edit"), _el("Audio")]
CAPTION = [
    _el("Write a caption", bounds=(100, 1800, 900, 1900), clickable=True),
    _el("Share", bounds=(900, 2200, 1050, 2320), clickable=True),
]
SHARED = [_el("Your reel has been shared", bounds=(300, 1200, 800, 1300)), *NAV]
REEL = [_el(desc="More options", bounds=(900, 150, 1050, 300), clickable=True), _el("Like")]
SHARE_SHEET = [
    _el("Dismiss", bounds=(100, 1700, 900, 1790), clickable=True),
    _el("Copy link", bounds=(100, 1800, 900, 1900), clickable=True),
    _el("Share to"),
]


class ReplayScreen:
    """A scripted screen whose states are element lists; one state can be a saved XML dump."""

    def __init__(self, states: dict[str, list[Element]], state: str = "home") -> None:
        self.states = states
        self.state = state
        self.taps: list[str] = []
        self.typed: list[str] = []
        self._clipboard = "https://www.instagram.com/reel/C1xYzAbCdEf/"

    def elements(self) -> list[Element]:
        return list(self.states[self.state])

    def tap(self, element: Element) -> None:
        label = (element.text or element.desc or "").strip()
        self.taps.append(label or "row")
        moves = {
            ("home", "Profile"): "profile",
            ("home", "Create"): "new_post",
            ("new_post", "Next"): "editor",
            ("editor", "Next"): "caption",
            ("caption", "Share"): "shared",
            ("shared", "Profile"): "profile",
            ("reel", "More options"): "share_sheet",
        }
        target = moves.get((self.state, label))
        if target:
            self.state = target

    def tap_point(self, x: int, y: int) -> None:
        self.taps.append(f"point:{x},{y}")
        if self.state == "profile":
            self.state = "reel"

    def press_back(self) -> None:
        self.taps.append("back")
        if self.state == "profile":
            self.state = "home"
        elif self.state == "share_sheet":
            self.state = "reel"
        elif self.state in ("reel", "editor"):
            self.state = "home"

    def type_text(self, text: str, min_ms: int = 40, max_ms: int = 110, index: int = 0) -> None:
        self.typed.append(text)

    def type_secret(self, secret, index: int = 1) -> None:
        self.typed.append("<secret>")

    def set_text(self, text: str) -> None:
        self.typed.append(text)
        if self.state == "caption":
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


@pytest.fixture()
def journal(tmp_path):
    j = Journal(tmp_path / "robot.db")
    j.start_job("job-1", "post")
    yield j
    j.close()


def spec(upload_id: str = "u1") -> PostSpec:
    return PostSpec(upload_id=upload_id, platform="instagram", video=Path("x.mp4"), length_s=62.0,
                    caption="nice one", hashtags=["#g2g"])


def _states(**extra: list[Element]) -> dict[str, list[Element]]:
    states = {
        "home": HOME, "profile": PROFILE, "new_post": NEW_POST, "editor": EDITOR,
        "caption": CAPTION, "shared": SHARED, "reel": REEL, "share_sheet": SHARE_SHEET,
    }
    states.update(extra)
    return states


def _poster(screen: ReplayScreen, journal: Journal, tmp_path, job_id: str = "job-1") -> InstagramPoster:
    return InstagramPoster(LinkedPhone(screen), screen, journal, job_id, incidents_dir=tmp_path / "incidents")


def _bundles(tmp_path) -> list[dict]:
    return incidents.load_incidents(tmp_path / "incidents")


def test_the_templates_sheet_fixture_is_closed_with_back_and_continues(journal, monkeypatch, tmp_path) -> None:
    """Instagram 457 templates sheet ("Browse" / "Saved") closes with Back and reaches caption."""
    _fake_clock(monkeypatch)
    templates = load_xml_fixture(FIXTURES / "2026-12-04-instagram-templates-sheet.xml")
    seen = {"shown": False}

    class TemplatesScreen(ReplayScreen):
        def tap(self, element: Element) -> None:
            label = (element.text or element.desc or "").strip()
            if self.state == "new_post" and label == "Next" and not seen["shown"]:
                seen["shown"] = True
                self.taps.append(label)
                self.state = "templates"
                return
            super().tap(element)

        def press_back(self) -> None:
            if self.state == "templates":
                self.taps.append("back")
                self.state = "editor"
                return
            super().press_back()

    screen = TemplatesScreen(_states(templates=templates), state="home")
    result = _poster(screen, journal, tmp_path).post(spec(), dry_run=True)

    assert result.outcome == "dry_run"
    assert screen.state == "caption"
    assert "back" in screen.taps
    assert "Browse" not in screen.taps
    assert "Share" not in screen.taps


def test_the_play_edits_sheet_fixture_is_backed_out_without_install(journal, monkeypatch, tmp_path) -> None:
    """Google Play 'Edits: Video Editor' install sheet backs out without tapping Install."""
    _fake_clock(monkeypatch)
    play_sheet = load_xml_fixture(FIXTURES / "2026-12-04-instagram-play-edits-sheet.xml")
    seen = {"shown": False}

    class PlaySheetScreen(ReplayScreen):
        def tap(self, element: Element) -> None:
            label = (element.text or element.desc or "").strip()
            if self.state == "editor" and label == "Next" and not seen["shown"]:
                seen["shown"] = True
                self.taps.append(label)
                self.state = "play_sheet"
                return
            super().tap(element)

        def press_back(self) -> None:
            if self.state == "play_sheet":
                self.taps.append("back")
                self.state = "caption"
                return
            super().press_back()

    screen = PlaySheetScreen(_states(play_sheet=play_sheet), state="home")
    result = _poster(screen, journal, tmp_path).post(spec(), dry_run=True)

    assert result.outcome == "dry_run"
    assert seen["shown"] is True
    assert "Install" not in screen.taps
    assert "back" in screen.taps
    assert "Share" not in screen.taps


def test_the_keep_editing_draft_fixture_starts_new_video_and_never_discards(journal, monkeypatch, tmp_path) -> None:
    """Keep editing your draft? taps Start new video, never Discard, and reaches caption."""
    _fake_clock(monkeypatch)
    draft_ask = load_xml_fixture(FIXTURES / "2026-12-04-instagram-keep-editing-draft.xml")

    class DraftScreen(ReplayScreen):
        def tap(self, element: Element) -> None:
            label = (element.text or element.desc or "").strip()
            if self.state == "home" and label == "Create":
                self.taps.append(label)
                self.state = "draft_ask"
                return
            if self.state == "draft_ask" and label == "Start new video":
                self.taps.append(label)
                self.state = "new_post"
                return
            super().tap(element)

    screen = DraftScreen(_states(draft_ask=draft_ask), state="home")
    result = _poster(screen, journal, tmp_path).post(spec(), dry_run=True)

    assert result.outcome == "dry_run"
    assert "Start new video" in screen.taps
    assert "Discard" not in screen.taps
    assert "Keep editing" not in screen.taps
    assert "Share" not in screen.taps


def test_the_logged_out_fixture_stops_the_brand_with_a_bundle(journal, monkeypatch, tmp_path) -> None:
    """Guard 0: a logged-out Instagram account stops the brand immediately and saves a bundle."""
    _fake_clock(monkeypatch)
    logged_out = load_xml_fixture(FIXTURES / "2026-12-04-instagram-logged-out.xml")
    screen = ReplayScreen(_states(logged_out=logged_out), state="logged_out")

    with pytest.raises(NonRecoverableStop) as caught:
        _poster(screen, journal, tmp_path).post(spec())

    assert caught.value.scope == "brand"
    assert caught.value.kind == "logged_out"
    assert journal.pressed("job-1", "u1") is False
    assert screen.taps == []
    bundles = _bundles(tmp_path)
    assert bundles, "a stop must leave an incident bundle"
    folder = Path(bundles[0]["dir"])
    assert (folder / "incident.json").exists()
    assert (folder / "screenshot.png").exists()
    assert (folder / "hierarchy.xml").read_text(encoding="utf-8").strip()


@pytest.mark.parametrize("mode", ["missing", "disabled"])
def test_a_missing_or_disabled_share_button_fails_before_the_press(journal, monkeypatch, tmp_path, mode) -> None:
    """Rule 2 of §4: the Share button must be found and enabled before claiming the journal."""
    _fake_clock(monkeypatch)
    if mode == "missing":
        caption = [e for e in CAPTION if (e.text or e.desc).strip() != "Share"]
    else:
        caption = [_el("Write a caption", bounds=(100, 1800, 900, 1900), clickable=True),
                   _el("Share", bounds=(900, 2200, 1050, 2320), clickable=True, enabled=False)]
    screen = ReplayScreen(_states(caption=caption))

    result = _poster(screen, journal, tmp_path).post(spec())

    assert result.outcome == "failed_before_post"
    assert "Share" in (result.reason or "")
    assert journal.pressed("job-1", "u1") is False
    assert "Share" not in screen.taps


def test_a_failed_share_tap_is_recorded_unsure_and_never_repeated(journal, monkeypatch, tmp_path) -> None:
    """A Share tap that raises after claim is UNSURE with a bundle, and a second post never taps Share."""
    _fake_clock(monkeypatch)
    monkeypatch.setattr("robotapp.post.instagram.engage", lambda phone: 0.0)

    class TapRaises(ReplayScreen):
        def tap(self, element: Element) -> None:
            if (element.text or element.desc).strip() == "Share" and self.state == "caption":
                self.taps.append("Share")
                raise TimeoutError("the tap landed, the answer did not")
            super().tap(element)

    screen = TapRaises(_states())
    first = _poster(screen, journal, tmp_path).post(spec())

    assert first.outcome == "unsure_after_post"
    assert screen.taps.count("Share") == 1
    assert journal.pressed("job-1", "u1") is True
    assert [b["result"] for b in _bundles(tmp_path)] == ["unsure_after_post"]

    again = _poster(screen, journal, tmp_path).post(spec())
    assert again.outcome == "failed_before_post"
    assert screen.taps.count("Share") == 1


def test_an_already_claimed_upload_never_presses_share_again(journal, monkeypatch, tmp_path) -> None:
    """Both the same job and a later job refuse to press Share when the journal holds the claim."""
    _fake_clock(monkeypatch)
    monkeypatch.setattr("robotapp.post.instagram.engage", lambda phone: 0.0)
    journal.claim_press("job-1", "u1", "instagram")

    same_job = _poster(ReplayScreen(_states()), journal, tmp_path, job_id="job-1").post(spec())
    assert same_job.outcome == "unsure_after_post"
    assert "already pressed" in (same_job.reason or "")

    journal.start_job("job-2", "post")
    screen2 = ReplayScreen(_states())
    next_job = _poster(screen2, journal, tmp_path, job_id="job-2").post(spec())
    assert next_job.outcome == "unsure_after_post"
    assert "job-1" in (next_job.reason or "")
    assert "Share" not in screen2.taps


def test_a_popup_after_share_clears_without_restart_second_press_or_dismiss_tap(journal, monkeypatch, tmp_path) -> None:
    """Post-press recovery clears a known sheet without restarting or pressing Share twice, and never taps Dismiss."""
    _fake_clock(monkeypatch)
    monkeypatch.setattr("robotapp.post.instagram.engage", lambda phone: 0.0)
    monkeypatch.setattr("robotapp.post.instagram.shortcode_time", lambda url: None)
    restarts: list[int] = []
    info_sheet = [_el("Your posts will be shared as reels"), _el("OK", bounds=(400, 1500, 680, 1620), clickable=True)]

    class StuckAfterShare(ReplayScreen):
        def __init__(self) -> None:
            super().__init__(_states(info_sheet=info_sheet), state="home")
            self.popup_pending = True

        def tap(self, element: Element) -> None:
            label = (element.text or element.desc or "").strip()
            if self.state == "caption" and label == "Share" and self.popup_pending:
                self.popup_pending = False
                self.taps.append(label)
                self.state = "info_sheet"
                return
            if self.state == "info_sheet" and label == "OK":
                self.taps.append(label)
                self.state = "shared"
                return
            super().tap(element)

    screen = StuckAfterShare()
    poster = _poster(screen, journal, tmp_path)
    poster._restart_from_open = lambda: restarts.append(1)

    result = poster.post(spec())

    assert restarts == []
    assert result.outcome == "posted"
    assert result.url == "https://www.instagram.com/reel/C1xYzAbCdEf/"
    assert screen.taps.count("Share") == 1
    assert "OK" in screen.taps
    assert "Dismiss" not in screen.taps
    assert journal.pressed("job-1", "u1") is True


def test_new_post_switches_from_wrong_selected_video_to_matching_length(journal, monkeypatch, tmp_path) -> None:
    """When New post pre-selects a 51s video, switch to the unselected 59s tile before Next."""
    _fake_clock(monkeypatch)
    selected_51 = [
        _el("Cancel", bounds=(20, 60, 140, 200), clickable=True),
        _el("New post", bounds=(300, 60, 700, 200)),
        _el("Next", bounds=(900, 60, 1050, 200), clickable=True),
        _el("Recents", bounds=(40, 1300, 300, 1400), clickable=True),
        _el("Select", bounds=(40, 600, 300, 700), clickable=True),
        _el("0:51", bounds=(40, 2100, 200, 2160)),
        _el("", desc="Selected Video thumbnail created on December 4, 2026 6:01 AM",
            bounds=(0, 1450, 353, 1750), clickable=True),
        _el("", desc="Unselected Video thumbnail created on December 4, 2026 5:34 AM",
            bounds=(360, 1450, 713, 1750), clickable=True),
    ]
    selected_59 = [
        _el("Cancel", bounds=(20, 60, 140, 200), clickable=True),
        _el("New post", bounds=(300, 60, 700, 200)),
        _el("Next", bounds=(900, 60, 1050, 200), clickable=True),
        _el("Recents", bounds=(40, 1300, 300, 1400), clickable=True),
        _el("Select", bounds=(40, 600, 300, 700), clickable=True),
        _el("0:59", bounds=(40, 2100, 200, 2160)),
        _el("", desc="Unselected Video thumbnail created on December 4, 2026 6:01 AM",
            bounds=(0, 1450, 353, 1750), clickable=True),
        _el("", desc="Selected Video thumbnail created on December 4, 2026 5:34 AM",
            bounds=(360, 1450, 713, 1750), clickable=True),
    ]

    class SwitchPickerScreen(ReplayScreen):
        def tap(self, element: Element) -> None:
            desc = (element.desc or "").strip()
            if self.state == "new_post" and desc.startswith("Unselected Video thumbnail"):
                self.taps.append(desc)
                self.state = "new_post_59"
                return
            if self.state == "new_post_59" and (element.text or "").strip() == "Next":
                self.taps.append("Next")
                self.state = "editor"
                return
            super().tap(element)

    screen = SwitchPickerScreen(_states(new_post=selected_51, new_post_59=selected_59))
    result = _poster(screen, journal, tmp_path).post(
        PostSpec(upload_id="u1", platform="instagram", video=Path("x.mp4"), length_s=59.25, caption="nice one"),
        dry_run=True,
    )

    assert result.outcome == "dry_run"
    assert any(t.startswith("Unselected Video thumbnail") for t in screen.taps)
    assert "Share" not in screen.taps

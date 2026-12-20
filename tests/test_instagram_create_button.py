"""Tests for Bug #22: Instagram poster _open_reel_camera leaves Profile / matches Create New."""

from __future__ import annotations

from robotapp.fake import FakePhone, fake_guard
from robotapp.post.instagram import InstagramPoster
from robotapp.ui import Element


class _ProfileCreateScreen:
    """Replays modern Instagram Profile with top-left 'Create New' (:id/profile_header_create_button)."""

    def __init__(self, *, home_works: bool) -> None:
        self.home_works = home_works
        self.state = "profile"
        self.taps: list[str] = []

    def size(self) -> tuple[int, int]:
        return (1080, 2460)

    def tap(self, el: Element) -> None:
        self.taps.append(el.desc or el.text or el.resource_id)
        if self.state == "profile" and el.says("Home") and self.home_works:
            self.state = "home"
        elif el.desc in ("Create New", "Create a post, story, reel or live video") or el.resource_id.endswith(":id/profile_header_create_button"):
            self.state = "sheet"
        elif self.state == "sheet" and el.says("Reel"):
            self.state = "camera"

    def press_back(self) -> None:
        return None

    def elements(self, force_ocr: bool = False) -> list[Element]:
        del force_ocr
        nav = [
            Element(desc="Home", resource_id="com.instagram.android:id/feed_tab", bounds=(0, 2196, 216, 2340), clickable=True),
            Element(desc="Reels", resource_id="com.instagram.android:id/clips_tab", bounds=(216, 2196, 432, 2340), clickable=True),
            Element(desc="Profile", resource_id="com.instagram.android:id/profile_tab", bounds=(864, 2196, 1080, 2340), clickable=True),
        ]
        if self.state == "profile":
            return [
                Element(desc="Create New", resource_id="com.instagram.android:id/profile_header_create_button", bounds=(0, 108, 144, 276), clickable=True),
                Element(text="Edit profile", bounds=(36, 1007, 474, 1103), clickable=True),
                Element(desc="Reels", resource_id="com.instagram.android:id/profile_tab_icon_view", bounds=(360, 1889, 720, 2033), clickable=True),
                *nav,
            ]
        if self.state == "home":
            return [
                Element(desc="Create a post, story, reel or live video", bounds=(0, 108, 144, 276), clickable=True),
                *nav,
            ]
        if self.state == "sheet":
            return [
                Element(desc="Reels", resource_id="com.instagram.android:id/clips_tab", bounds=(216, 2196, 432, 2340), clickable=True),
                Element(text="Reel", bounds=(80, 1650, 980, 1750), clickable=True),
                Element(text="Post", bounds=(80, 1780, 980, 1880), clickable=True),
            ]
        return [Element(text="New post", bounds=(40, 120, 420, 200))]


def test_instagram_open_reel_camera_switches_from_profile_to_home() -> None:
    phone = FakePhone(guard=fake_guard())
    screen = _ProfileCreateScreen(home_works=True)
    poster = InstagramPoster(phone, screen, None, "ig-bug22-home", user=11)  # type: ignore[arg-type]
    poster._open_reel_camera()
    assert screen.state == "camera"
    assert "Home" in screen.taps
    assert "Create a post, story, reel or live video" in screen.taps


def test_instagram_open_reel_camera_accepts_profile_create_new_and_ignores_clips_tab() -> None:
    phone = FakePhone(guard=fake_guard())
    screen = _ProfileCreateScreen(home_works=False)
    poster = InstagramPoster(phone, screen, None, "ig-bug22-create-new", user=11)  # type: ignore[arg-type]
    poster._open_reel_camera()
    assert screen.state == "camera"
    assert "Create New" in screen.taps
    assert "Reel" in screen.taps
    assert "Reels" not in screen.taps

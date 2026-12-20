"""Tests for Bug #23: Instagram editor Play Store Edits sheet escalation & Edits promo dismissal."""

from __future__ import annotations

from robotapp.fake import FakePhone, fake_guard
from robotapp.post.instagram import InstagramPoster
from robotapp.ui import Element


class _StickyPlaySheetScreen:
    """Replays Google Play HsdpAlias sheet that ignores Back and closes on Close button or force-stop."""

    def __init__(self, *, close_works: bool) -> None:
        self.close_works = close_works
        self.state = "play"
        self.taps: list[str] = []
        self.backs = 0

    def size(self) -> tuple[int, int]:
        return (1080, 2460)

    def tap(self, el: Element) -> None:
        label = el.desc or el.text or el.resource_id
        self.taps.append(label)
        if self.state == "play" and label in ("Close", "Close sheet") and self.close_works:
            self.state = "editor"

    def press_back(self) -> None:
        self.backs += 1

    def elements(self) -> list[Element]:
        if self.state == "play":
            return [
                Element(desc="Close sheet", bounds=(0, 0, 1080, 554), clickable=True),
                Element(desc="Google Play", bounds=(72, 566, 768, 710), clickable=True),
                Element(desc="Close", bounds=(960, 602, 1032, 674), clickable=True),
                Element(text="Edits: Video Editor", bounds=(324, 758, 929, 854)),
                Element(text="Install", bounds=(481, 1280, 601, 1340), clickable=True),
            ]
        return [
            Element(desc="Next", resource_id="com.instagram.android:id/clips_right_action_button", bounds=(810, 2202, 1044, 2340), clickable=True),
        ]


def test_play_sheet_escalates_from_back_to_close_button() -> None:
    phone = FakePhone(guard=fake_guard())
    screen = _StickyPlaySheetScreen(close_works=True)
    poster = InstagramPoster(phone, screen, None, "ig-bug23-close", user=11)  # type: ignore[arg-type]
    els = poster._screen_past_sheets(timeout_s=10.0)
    assert screen.backs == 1
    assert "Close" in screen.taps
    assert poster._find_next(els) is not None


def test_play_sheet_escalates_to_force_stop_vending_when_back_and_close_fail() -> None:
    phone = FakePhone(guard=fake_guard())
    screen = _StickyPlaySheetScreen(close_works=False)
    stopped: list[tuple[str, int]] = []
    started: list[tuple[str, int]] = []

    def _force_stop(pkg: str, user: int = 0) -> None:
        stopped.append((pkg, user))
        if pkg == "com.android.vending":
            screen.state = "editor"

    def _start_app(pkg: str, user: int = 0) -> None:
        started.append((pkg, user))

    phone.force_stop = _force_stop  # type: ignore[method-assign]
    phone.start_app = _start_app  # type: ignore[method-assign]
    poster = InstagramPoster(phone, screen, None, "ig-bug23-stop", user=11)  # type: ignore[arg-type]
    els = poster._screen_past_sheets(timeout_s=10.0)
    assert ("com.android.vending", 11) in stopped
    assert ("com.instagram.android", 11) in started
    assert poster._find_next(els) is not None


def test_edits_promo_prefers_not_now_over_continue_and_never_loops_into_play() -> None:
    phone = FakePhone(guard=fake_guard())

    class _PromoScreen:
        def __init__(self) -> None:
            self.state = "promo"
            self.taps: list[str] = []

        def size(self) -> tuple[int, int]:
            return (1080, 2460)

        def tap(self, el: Element) -> None:
            label = el.text or el.desc
            self.taps.append(label)
            if self.state == "promo" and label == "Continue":
                self.state = "play"
            elif self.state == "promo" and label == "Not now":
                self.state = "editor"

        def press_back(self) -> None:
            if self.state == "play":
                self.state = "promo"

        def elements(self) -> list[Element]:
            if self.state == "promo":
                return [
                    Element(text="Try Edits for your reels", bounds=(80, 1200, 1000, 1300)),
                    Element(text="Continue", bounds=(80, 1600, 1000, 1720), clickable=True),
                    Element(text="Not now", bounds=(80, 1760, 1000, 1880), clickable=True),
                ]
            if self.state == "play":
                return [Element(text="Google Play"), Element(text="Edits: Video Editor"), Element(text="Install")]
            return [Element(desc="Next", resource_id="com.instagram.android:id/clips_right_action_button", bounds=(810, 2202, 1044, 2340), clickable=True)]

    screen = _PromoScreen()
    poster = InstagramPoster(phone, screen, None, "ig-bug23-promo", user=11)  # type: ignore[arg-type]
    els = poster._screen_past_sheets(timeout_s=10.0)
    assert screen.taps == ["Not now"]
    assert poster._find_next(els) is not None


def test_find_next_prefers_clips_right_action_button_and_ignores_next_level_text() -> None:
    els = [
        Element(text="Next-level editing in Edits", bounds=(60, 1500, 800, 1580), clickable=True),
        Element(desc="Next", resource_id="com.instagram.android:id/clips_right_action_button", bounds=(810, 2202, 1044, 2340), clickable=True),
    ]
    found = InstagramPoster._find_next(els)
    assert found is not None
    assert found.resource_id == "com.instagram.android:id/clips_right_action_button"
    assert InstagramPoster._find_next([els[0]]) is None

"""Regression tests for Instagram adaptive polling, profile detection, and mid-upload u2 reconnect."""

from __future__ import annotations

from pathlib import Path

from robotapp.fake import FakePhone
from robotapp.journal import Journal
from robotapp.post.instagram import InstagramPoster
from robotapp.ui import Element


def _el(text: str = "", desc: str = "") -> Element:
    return Element(text=text, desc=desc, resource_id="", bounds=(0, 0, 100, 100), clickable=True, enabled=True)


def test_instagram_profile_detection_does_not_confuse_home_following_tab() -> None:
    home_els = [_el("For you"), _el("Following"), _el(desc="Home"), _el(desc="Create"), _el(desc="Profile")]
    profile_els = [_el("@speedclips"), _el("Edit profile"), _el("Share profile"), _el("Followers"), _el("Following")]
    assert InstagramPoster._on_profile_page(home_els) is False
    assert InstagramPoster._on_profile_page(profile_els) is True


def test_instagram_wait_shared_self_heals_transient_u2_disconnect(tmp_path: Path, monkeypatch) -> None:
    phone = FakePhone()
    journal = Journal(tmp_path / "j.db")
    reconnects = [0]

    class DropOnceScreen:
        def __init__(self, drop: bool) -> None:
            self._drop = drop

        def elements(self) -> list[Element]:
            if self._drop:
                self._drop = False
                raise RuntimeError("uiautomator2 server disconnected")
            return [_el("Your reel has been shared")]

        def size(self) -> tuple[int, int]:
            return (1080, 2460)

    def reconnect() -> DropOnceScreen:
        reconnects[0] += 1
        return DropOnceScreen(drop=False)

    monkeypatch.setattr("robotapp.post.instagram.time.sleep", lambda _s: None)
    poster = InstagramPoster(phone, DropOnceScreen(drop=True), journal, "job-ig-drop", user=10, reconnect_screen=reconnect)
    poster._wait_shared(timeout_s=10.0)
    assert reconnects[0] == 1

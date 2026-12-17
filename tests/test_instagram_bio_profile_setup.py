"""Tests for Bug #8: Instagram Edit profile bio/name high-positioned EditText field (y=0.11h) and Save button."""

from __future__ import annotations

from types import SimpleNamespace

from robotapp.fake import FakePhone, fake_warmup_guard
from robotapp.ui import Element
from robotapp.warmup.base import VTUBERS_BRAND_ID, WarmupSessionDriver, WarmupSpec
from robotapp.warmup.profile_setup import setup_instagram_profile


class _InstagramBioHighFieldScreen:
    """Simulates Instagram Edit profile where Bio EditText sits at y=270 (0.11h, above old 0.14h floor)."""

    def __init__(self) -> None:
        self.state = "profile"
        self.typed: list[str] = []

    def size(self) -> tuple[int, int]:
        return (1080, 2460)

    def tap(self, el: Element) -> None:
        if self.state == "profile" and el.says("Edit profile"):
            self.state = "edit_profile"
        elif self.state == "edit_profile" and ("bio" in f"{el.text} {el.desc}".lower() or el.resource_id.endswith(":id/bio_text")):
            self.state = "bio_editor"
        elif self.state == "bio_editor" and (el.says("Save") or el.says("Done")):
            self.state = "edit_profile"

    def set_text(self, text: str) -> None:
        self.typed.append(text)

    def press_back(self) -> None:
        if self.state == "bio_editor":
            self.state = "edit_profile"
        elif self.state == "edit_profile":
            self.state = "profile"

    def elements(self, force_ocr: bool = False) -> list[Element]:
        del force_ocr
        if self.state == "profile":
            return [
                Element(text="Edit profile", bounds=(40, 620, 520, 710), clickable=True),
                Element(text="Share profile", bounds=(560, 620, 1040, 710), clickable=True),
            ]
        if self.state == "edit_profile":
            return [
                Element(text="Edit profile", bounds=(160, 120, 620, 200)),
                Element(text="Add bio", resource_id="com.instagram.android:id/bio_text", bounds=(40, 920, 1040, 1020), clickable=True),
            ]
        # bio_editor: EditText starts at y=270 (0.11h < 0.14h) and saves via desc="Save"
        return [
            Element(text="Bio", bounds=(160, 120, 420, 200)),
            Element(desc="Save", bounds=(920, 110, 1060, 210), clickable=True),
            Element(text="", bounds=(40, 270, 1040, 410), clickable=True),
        ]


def test_instagram_profile_setup_bio_high_field_and_save_button() -> None:
    events: list[dict] = []
    bio = "lurking in chat since the first stream, mostly here for the chaos and the snacks"
    spec = WarmupSpec(
        job_id="ig-bug8-bio",
        brand="vtubers",
        brand_id=VTUBERS_BRAND_ID,
        user=11,
        proxy_id="p1",
        profile_id="prof-ig",
        platform="instagram",
        day_index=3,
        targets={"watch_time_s": 210},
        account_handle="horalixscripts8",
        profile_setup={"enabled": True, "dry_run": False, "fields": ["bio"], "max_fields": 1, "bio": bio},
    )
    phone = FakePhone(guard=fake_warmup_guard())
    screen = _InstagramBioHighFieldScreen()
    driver = WarmupSessionDriver(spec, phone, screen, events.append, clock=lambda: 100.0, sleep=lambda _s: None)
    poster = SimpleNamespace(_tap_nav=lambda _tab: True)

    assert setup_instagram_profile(driver, poster) is True
    assert screen.typed == [bio]
    ev = [e for e in events if e.get("t") == "profile_setup"][-1]
    assert ev["ok"] is True and ev["verified"].get("bio") is True

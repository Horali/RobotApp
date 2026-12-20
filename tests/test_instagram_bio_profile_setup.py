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


class _InstagramPrismProfileScreen:
    """Replays modern Instagram Prism Edit profile where only the inner EditText opens Bio/Name."""

    def __init__(self) -> None:
        self.state = "profile"
        self.typed: list[str] = []
        self.tapped_xy: list[tuple[int, int]] = []
        self.hit_change_font = False

    def size(self) -> tuple[int, int]:
        return (1080, 2460)

    def tap(self, el: Element) -> None:
        if self.state == "profile" and el.says("Edit profile"):
            self.state = "edit_profile"
        elif self.state == "edit_profile":
            # Only the inner EditText (y1 >= 1383 for bio, y1 >= 798 for name) opens the sub-screen.
            if el.bounds == (96, 1383, 984, 1470):
                self.state = "bio_editor"
            elif el.bounds == (96, 798, 984, 886):
                self.state = "name_editor"
        elif self.state == "bio_editor":
            if el.resource_id.endswith(":id/form_field_second_right_add_on_button_card"):
                self.hit_change_font = True
            elif el.resource_id.endswith(":id/action_bar_button_action") and el.enabled:
                self.state = "edit_profile"
        elif self.state == "name_editor":
            if el.resource_id.endswith(":id/action_bar_button_action") and el.enabled:
                self.state = "edit_profile"

    def tap_xy(self, x: int, y: int) -> None:
        self.tapped_xy.append((x, y))
        if self.state == "bio_editor" and 629 <= x <= 972 and 593 <= y <= 695:
            self.hit_change_font = True

    def set_text(self, text: str) -> None:
        self.typed.append(text)

    def press_back(self) -> None:
        if self.state in {"bio_editor", "name_editor"}:
            self.state = "edit_profile"
        elif self.state == "edit_profile":
            self.state = "profile"

    def elements(self, force_ocr: bool = False) -> list[Element]:
        del force_ocr
        if self.state == "profile":
            return [
                Element(desc="Edit profile", resource_id="com.instagram.android:id/button_container", bounds=(36, 1007, 474, 1103), clickable=True),
                Element(desc="Share profile", resource_id="com.instagram.android:id/button_container", bounds=(492, 1007, 930, 1103), clickable=True),
            ]
        if self.state == "edit_profile":
            return [
                Element(text="Edit profile", desc="Edit profile", resource_id="com.instagram.android:id/action_bar_title", bounds=(216, 156, 533, 227), clickable=True),
                Element(text="Edit picture or avatar", resource_id="com.instagram.android:id/change_avatar_button", bounds=(314, 574, 766, 691), clickable=True),
                Element(resource_id="com.instagram.android:id/full_name", bounds=(0, 691, 1080, 886), clickable=True),
                Element(resource_id="com.instagram.android:id/prism_form_field_container", bounds=(48, 715, 1032, 886), clickable=True),
                Element(text="Name", resource_id="com.instagram.android:id/form_field_label_inline", bounds=(96, 770, 984, 831), clickable=False),
                Element(bounds=(96, 798, 984, 886), clickable=True),
                Element(resource_id="com.instagram.android:id/bio", bounds=(0, 1276, 1080, 1470), clickable=True),
                Element(resource_id="com.instagram.android:id/prism_form_field_container", bounds=(48, 1300, 1032, 1470), clickable=True),
                Element(text="Bio", resource_id="com.instagram.android:id/form_field_label_inline", bounds=(96, 1355, 984, 1416), clickable=False),
                Element(bounds=(96, 1383, 984, 1470), clickable=True),
            ]
        if self.state == "bio_editor":
            return [
                Element(text="Bio", desc="Bio", resource_id="com.instagram.android:id/action_bar_title", bounds=(216, 156, 308, 227), clickable=True),
                Element(desc="Done", resource_id="com.instagram.android:id/action_bar_button_action", bounds=(888, 111, 1056, 276), clickable=True, enabled=bool(self.typed)),
                Element(resource_id="com.instagram.android:id/edit_bio_layout", bounds=(0, 276, 1080, 2340), clickable=False),
                Element(resource_id="com.instagram.android:id/prism_form_field_container", bounds=(48, 336, 1032, 719), clickable=True),
                Element(text="Bio", resource_id="com.instagram.android:id/form_field_label_top", bounds=(96, 366, 984, 419), clickable=False),
                Element(bounds=(96, 419, 984, 719), clickable=True),
                Element(resource_id="com.instagram.android:id/form_field_second_right_add_on_button_card", bounds=(629, 593, 972, 695), clickable=True),
                Element(text="Change font", resource_id="com.instagram.android:id/form_field_second_right_add_on_button_text", bounds=(629, 593, 972, 695), clickable=False),
            ]
        return [
            Element(text="Name", desc="Name", resource_id="com.instagram.android:id/action_bar_title", bounds=(216, 156, 381, 227), clickable=True),
            Element(desc="Done", resource_id="com.instagram.android:id/action_bar_button_action", bounds=(888, 111, 1056, 276), clickable=True, enabled=True),
            Element(resource_id="com.instagram.android:id/edit_profile_fields", bounds=(0, 276, 1080, 813), clickable=False),
            Element(resource_id="com.instagram.android:id/prism_form_field_container", bounds=(48, 336, 1032, 507), clickable=True),
            Element(text="Name", resource_id="com.instagram.android:id/form_field_label_top", bounds=(96, 366, 984, 419), clickable=False),
            Element(bounds=(96, 419, 984, 507), clickable=True),
        ]


def test_instagram_prism_bio_taps_inner_edittext_and_avoids_change_font() -> None:
    events: list[dict] = []
    bio = "lurking in chat since the first stream, mostly here for the chaos and the snacks"
    spec = WarmupSpec(
        job_id="ig-bug12-prism-bio",
        brand="vtubers",
        brand_id=VTUBERS_BRAND_ID,
        user=11,
        proxy_id="p1",
        profile_id="prof-ig",
        platform="instagram",
        day_index=3,
        targets={"watch_time_s": 300},
        account_handle="horalixscripts8",
        profile_setup={"enabled": True, "dry_run": False, "fields": ["bio"], "max_fields": 1, "bio": bio},
    )
    phone = FakePhone(guard=fake_warmup_guard())
    screen = _InstagramPrismProfileScreen()
    driver = WarmupSessionDriver(spec, phone, screen, events.append, clock=lambda: 100.0, sleep=lambda _s: None)
    poster = SimpleNamespace(_tap_nav=lambda _tab: True)

    assert setup_instagram_profile(driver, poster) is True
    assert screen.typed == [bio]
    assert screen.hit_change_font is False
    ev = [e for e in events if e.get("t") == "profile_setup"][-1]
    assert ev["ok"] is True and ev["verified"].get("bio") is True


def test_instagram_prism_name_taps_inner_edittext_and_saves() -> None:
    events: list[dict] = []
    spec = WarmupSpec(
        job_id="ig-bug12-prism-name",
        brand="vtubers",
        brand_id=VTUBERS_BRAND_ID,
        user=11,
        proxy_id="p1",
        profile_id="prof-ig",
        platform="instagram",
        day_index=4,
        targets={"watch_time_s": 300},
        account_handle="horalixscripts8",
        profile_setup={"enabled": True, "dry_run": False, "fields": ["name"], "max_fields": 1, "display_name": "Marcus"},
    )
    phone = FakePhone(guard=fake_warmup_guard())
    screen = _InstagramPrismProfileScreen()
    driver = WarmupSessionDriver(spec, phone, screen, events.append, clock=lambda: 100.0, sleep=lambda _s: None)
    poster = SimpleNamespace(_tap_nav=lambda _tab: True)

    assert setup_instagram_profile(driver, poster) is True
    assert screen.typed == ["Marcus"]
    ev = [e for e in events if e.get("t") == "profile_setup"][-1]
    assert ev["ok"] is True and ev["verified"].get("name") == "Marcus"
